"""What the three researchers have learned: stored, tied to a real source, shown on /about (docs/ANALYSIS_RESEARCHERS.md)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api.researchers import make_router
from maya_sawa.databases.researcher_experience_db import ResearcherExperienceDatabase
from maya_sawa.services.market_presenters import PRESENTERS
from maya_sawa.services.researcher_experience import LIMITS, PER_DAY, PRONOUN, seeds

NOW = datetime(2026, 12, 25, 1, tzinfo=timezone.utc)
AGENT = "agent:scheduled-analysis"
ROOT = Path(__file__).resolve().parents[2]


class Analyses:
    """Revision 7 of 3081 and revision 2 of the leverage node exist."""
    def exists(self, kind, code, revision):
        return (kind, code, revision) in {("stock", "3081", 7), ("macro-node", "FOCUS-LEVERAGE", 2), ("macro", "US", 40)}

    def work(self, since):
        return [("stock", "3081", 2), ("stock", "2454", 1), ("macro", "US", 1)]


class Readings:
    def published(self, *, day=None, limit=100):
        rows = [{"day": "2026-12-24", "content": "大盤下跌。\n\n聯亞營收成長。", "speakers": ["maya", "uiobbeci"]}]
        return [row for row in rows if day in (None, row["day"])]


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(make_router(ResearcherExperienceDatabase(engine), Analyses(), Readings(), lambda: AGENT, now=lambda: NOW))
    return TestClient(app)


def lesson(**changed):
    return {"skill": "accounts", "subject": {"zh": "3081 聯亞", "en": "3081 LandMark"}, "source": "stock:3081:7",
            "title": {"zh": "營收成長，存貨也要一起看", "en": "Revenue grew; check inventory too"},
            "lesson": {"zh": "營收年增三倍，但存貨天數同時拉長，先確認存貨變成現金，再說需求被驗證。",
                       "en": "Revenue tripled while inventory days grew, so cash collection has to be confirmed first."}, **changed}


def post(client, who="uiobbeci", **changed):
    return client.post(f"/market/researchers/{who}/experience", json=lesson(**changed))


def test_a_lesson_is_stored_once_and_counts_for_its_skill(client):
    assert post(client).json()["saved"] is True
    assert post(client).status_code == 409
    people = {row["id"]: row for row in client.get("/market/researchers").json()["researchers"]}
    skill = next(row for row in people["uiobbeci"]["skills"] if row["id"] == "accounts")
    assert (skill["count"], skill["latest"]) == (1, "2026-12-25")
    assert people["uiobbeci"]["experience"][0]["title"]["en"] == "Revenue grew; check inventory too"
    assert people["maya"]["experience"] == []
    assert "created" not in str(people).lower() and AGENT not in str(people)


@pytest.mark.parametrize("changed, status", [
    ({"skill": "leverage"}, 422),                                      # Maya's skill
    ({"source": "stock:3081:99"}, 422),                                # no such version
    ({"source": "macro:US:40"}, 422),                                  # Chin's analysis
    ({"source": "https://example.com"}, 422),
    ({"subject": {"zh": "聯亞", "en": ""}}, 422),
    ({"title": {"zh": "營收成長", "en": ""}}, 422),                       # both languages
    ({"lesson": {"zh": "她發現存貨天數同時拉長，營收成長不等於現金進來了。", "en": "Inventory days grew while revenue rose."}}, 422),
    ({"lesson": {"zh": "存貨天數同時拉長，營收成長不等於現金進來了。", "en": "She noticed that inventory days grew while revenue rose."}}, 422),
])
def test_what_is_refused(client, changed, status):
    assert post(client, **changed).status_code == status


def test_a_reading_counts_only_for_those_who_spoke_in_it(client):
    assert post(client, source="daily:2026-12-24").status_code == 200
    chin = lesson(skill="rates", source="daily:2026-12-24")
    assert client.post("/market/researchers/chin/experience", json=chin).status_code == 422
    assert client.post("/market/researchers/nobody/experience", json=lesson()).status_code == 404


def test_the_leverage_node_belongs_to_maya(client):
    assert post(client, "maya", skill="leverage", source="macro-node:FOCUS-LEVERAGE:2").status_code == 200
    assert post(client, "chin", skill="rates", source="macro-node:FOCUS-LEVERAGE:2").status_code == 422


def test_there_is_a_daily_limit_so_only_real_lessons_are_written(client):
    skills = [skill["id"] for skill in PRESENTERS["uiobbeci"]["skills"]]
    answers = [post(client, skill=skill).status_code for skill in skills]
    assert answers == [200] * PER_DAY + [429] * (len(skills) - PER_DAY)


def test_the_researcher_reads_her_own_past_before_writing(client):
    post(client)
    assert len(client.get("/market/researchers/uiobbeci/experience?skill=accounts").json()["experience"]) == 1
    assert client.get("/market/researchers/uiobbeci/experience?skill=peers").json()["experience"] == []


def test_the_work_done_is_counted_per_researcher(client):
    people = {row["id"]: row for row in client.get("/market/researchers").json()["researchers"]}
    assert people["uiobbeci"]["work"] == {"analyses": 3, "subjects": 2, "readings": 1}
    assert people["chin"]["work"] == {"analyses": 1, "subjects": 1, "readings": 0}
    assert people["maya"]["work"] == {"analyses": 0, "subjects": 0, "readings": 1}


def test_the_starting_experience_comes_from_published_readings_and_is_added_once():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db, rows = ResearcherExperienceDatabase(engine), seeds()
    assert {row["researcher"] for row in rows} == {"maya", "chin", "uiobbeci"}
    for row in rows:
        assert row["skill"] in {skill["id"] for skill in PRESENTERS[row["researcher"]]["skills"]}
        assert row["source"].startswith("daily:2026-") and row["day"] == row["source"][6:]
        assert not PRONOUN.search(json.dumps(row, ensure_ascii=False))
        for (part, language), (least, most) in LIMITS.items():
            assert least <= len(row[part][language]) <= most, (row["source"], part, language)
    assert db.seed(rows) == len(rows) and db.seed(rows) == 0


def test_a_corrected_starting_text_replaces_the_old_one_but_not_what_a_researcher_wrote(client):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db, first = ResearcherExperienceDatabase(engine), seeds()[0]
    db.seed([first])
    db.add({**first, "source": "daily:2026-12-01"}, AGENT)
    changed = {**first, "title": {"zh": "改過的標題文字", "en": "A corrected title"}}
    db.seed([changed, {**changed, "source": "daily:2026-12-01"}])
    assert sorted(row["title"]["en"] for row in db.recent("maya")) == sorted(["A corrected title", first["title"]["en"]])


def test_the_first_table_without_an_english_subject_is_completed():
    from sqlalchemy import text
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ResearcherExperienceDatabase(engine).seed(seeds())
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE maya_researcher_experience DROP COLUMN subject_en"))
    db = ResearcherExperienceDatabase(engine)
    assert db.recent("chin")[0]["subject"] == {"zh": "美國 M2", "en": "美國 M2"}
    db.seed(seeds())
    assert db.recent("chin")[0]["subject"]["en"] == "U.S. M2"


def test_no_pronouns_for_the_researchers_in_what_the_site_and_the_writers_read():
    """Owner, 2026-12-25: name the person, never 她／她們."""
    config = json.loads((ROOT / "config/market-presenters.json").read_text(encoding="utf-8"))
    for who in ("maya", "chin", "uiobbeci"):
        for key in ("role", "covers", "leavesToOthers"):
            assert not PRONOUN.search(config[who][key])
    for path in (ROOT / "routines").glob("*.md"):
        assert "她" not in path.read_text(encoding="utf-8").replace("「她」", ""), path.name


@pytest.mark.parametrize("name", ["market-us-macro-sonnet.md", "market-us-macro-opus.md", "market-taiwan-sonnet.md",
                                  "market-taiwan-opus.md", "peer-comparison.md", "maya-daily-fallback.md", "maya-daily-review.md"])
def test_every_writer_reads_and_records_experience(name):
    text = (ROOT / "routines" / name).read_text(encoding="utf-8")
    assert "/market/researchers/{id}/experience" in text and "## 經驗" in text

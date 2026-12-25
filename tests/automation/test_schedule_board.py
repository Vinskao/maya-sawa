"""One board for every schedule (docs/SCHEDULE_BOARD.md): did it run, is it late, and is anything missing from the list?"""
import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases import schedule_run_db as run_db
from maya_sawa.databases.daily_maya_db import DailyMayaDatabase
from maya_sawa.services import notice_digest, schedule_board as sb, schedule_log
from maya_sawa.services.schedules import BY_ID, NOT_SCHEDULES, SCHEDULES, At, Every, from_title

ROOT = Path(__file__).resolve().parents[2]
TPE = timezone(timedelta(hours=8))
at = lambda month, day, hour, minute=0, year=2026: datetime(year, month, day, hour, minute, tzinfo=TPE)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    found = run_db.ScheduleRunDatabase(engine)
    monkeypatch.setattr(run_db, "_db", found)
    monkeypatch.setattr(schedule_log, "_written", {})
    return found


# ---------- nothing may be missing ----------

def test_every_loop_of_this_server_reports_or_has_a_reason_not_to():
    package, silent = ROOT / "maya_sawa", []
    for file in package.rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        name = file.relative_to(package).as_posix()
        for loop in re.split(r"(?=^ *async def )", text, flags=re.M):
            repeats = re.match(r" *async def (\w+)", loop) if "while True" in loop and "asyncio.sleep" in loop else None
            if repeats and "beat(" not in loop and not {name, f"{name}:{repeats[1]}"} & set(NOT_SCHEDULES):
                silent.append(f"{name}:{repeats[1]}")
    assert silent == [], "Call beat() and add it to services/schedules.py"


def test_every_beat_belongs_to_a_schedule_and_every_server_schedule_beats():
    source = "\n".join(file.read_text(encoding="utf-8") for file in (ROOT / "maya_sawa").rglob("*.py"))
    beats = set(re.findall(r'beat\("([\w-]+)"', source)) | {"news-tw", "news-us"}
    assert beats == {one.id for one in SCHEDULES if one.place == "server" and one.reports == "always"}


def test_every_routine_file_and_github_schedule_is_in_the_list():
    known = {one.routine for one in SCHEDULES if one.routine}
    retired = {"ai-visibility-codex", "ai-visibility-fix", "report-claim-extraction", "report-finder"}
    files = {file.stem for file in (ROOT / "routines").glob("*.md")}
    assert files - retired == known, "A routine file without a schedule, or the other way round"
    jobs = {file.name for file in (ROOT / ".github/workflows").glob("*.yml") if re.search(r"^\s+- cron:", file.read_text(encoding="utf-8"), re.M)}
    assert jobs == {one.workflow[1] for one in SCHEDULES if one.workflow and one.workflow[0].endswith("maya-sawa")}


def test_the_list_is_complete_and_keeps_the_owners_rule_on_models():
    assert len(BY_ID) == len(SCHEDULES)
    for one in SCHEDULES:
        assert all(one.name) and one.place in ("claude", "chatgpt", "codex", "github", "server", "muse")
        if one.place in ("claude", "chatgpt", "codex"):
            assert one.model, one.id
        if one.place == "claude" and not one.id.startswith("care-"):
            assert one.model == "Sonnet", "A Claude schedule that runs every day or week uses Sonnet"


# ---------- when is it late ----------

def test_a_daily_run_is_late_only_after_its_grace():
    daily = At(("15:40",))
    assert daily.late(at(12, 27, 15, 45), at(12, 28, 17)) is False     # today's still has ten minutes
    assert daily.late(at(12, 27, 15, 45), at(12, 28, 17, 11)) is True
    assert daily.late(at(12, 28, 15, 45), at(12, 28, 17, 11)) is False


def test_weekdays_and_days_of_the_month():
    closing = BY_ID["analysis-tw"].when
    assert closing.late(at(12, 25, 21, 40), at(12, 28, 20)) is False    # Friday's run is enough until Monday night
    assert closing.late(at(12, 25, 21, 40), at(12, 28, 23)) is True
    diary = BY_ID["diary"].when
    assert diary.late(at(11, 22, 23, 50), at(12, 22, 12)) is False
    assert diary.late(at(11, 22, 23, 50), at(12, 23, 12)) is True


def test_loops_are_late_after_a_missed_round():
    assert Every(timedelta(hours=6)).late(at(12, 26, 0), at(12, 26, 8)) is False
    assert Every(timedelta(hours=6)).late(at(12, 26, 0), at(12, 26, 10)) is True
    assert Every(timedelta(minutes=2)).late(at(12, 26, 0), at(12, 26, 0, 40)) is False


def test_times_are_written_for_taipei_in_both_languages():
    now = at(12, 26, 12)
    assert BY_ID["analysis-tw"].when.words(now) == ("週一至週五 21:15", "Mon–Fri 21:15")
    assert BY_ID["news-us"].when.words(now)[0] == "每天 21:00"           # 08:00 in New York, winter time
    assert BY_ID["news-us"].when.words(at(7, 1, 12))[0] == "每天 20:00"
    assert BY_ID["weekly-article"].when.words(now) == ("每週一 09:00", "Mon 09:00")
    assert BY_ID["diary"].when.words(now)[0] == "每月 22 日 23:30"
    assert BY_ID["social-posts"].when.words(now) == ("每 10 分鐘", "Every 10 minutes")
    assert BY_ID["macro-releases"].when.words(now) == ("每分鐘", "Every minute")
    assert BY_ID["timestamps"].when.words(now) == ("每小時", "Every hour")


def test_states():
    peer, now = BY_ID["peer-comparison"], at(12, 28, 18)
    assert sb.state(peer, (at(12, 28, 15, 50), None), now) == "ok"
    assert sb.state(peer, (at(12, 27, 15, 50), None), now) == "late"
    assert sb.state(peer, (at(12, 27, 15, 50), at(12, 28, 15, 50)), now) == "failed"
    assert sb.state(peer, (at(12, 28, 15, 55), at(12, 28, 15, 50)), now) == "ok"
    assert sb.state(peer, (None, None), at(12, 26, 10)) == "waiting"      # its first run on the board is this afternoon
    assert sb.state(peer, (None, None), now) == "late"
    assert sb.state(BY_ID["diary"], (None, None), now) == "waiting"
    assert sb.state(BY_ID["youtube"], (None, None), now) == "off"
    # Seen on the first day: an old notification is not proof that yesterday's run was missed, and 17:45 had simply not come yet.
    assert sb.state(BY_ID["annual-claims"], (at(12, 9, 19, 40), None), at(12, 25, 16, 42)) == "waiting"
    assert sb.state(BY_ID["annual-claims"], (at(12, 9, 19, 40), None), at(12, 26, 21, 5)) == "late"
    assert sb.state(BY_ID["institutions"], (None, None), at(12, 25, 16, 42)) == "waiting"
    assert sb.state(BY_ID["institutions"], (None, None), at(12, 28, 20)) == "late"
    assert sb.state(BY_ID["skills-audit"], (None, None), now) == "unseen"
    assert sb.state(BY_ID["opportunity-draft"], (at(10, 1, 1), None), now) == "ok"   # sends nothing in a week without a find


# ---------- how we know ----------

def test_usage_reports_and_notifications_name_their_schedule(db):
    assert from_title("台股收盤後").id == from_title("市場 AI 分析｜台股收盤後").id == "analysis-tw"
    assert from_title("市場報告｜審核 GPT 主張").id == "report-review" and from_title("機會池審核").id == "opportunity-review"
    assert from_title("每週維護 ty-multiverse-gateway").id == from_title("每週維護｜ty-multiverse-gateway").id == "care-ty-multiverse-gateway"
    asyncio.run(schedule_log.reported("美股與總經"))
    asyncio.run(schedule_log.told("IB 要重新登入"))
    asyncio.run(schedule_log.reported("新的排程"))
    assert set(db.all()) == {"analysis-us", "unknown:新的排程"}
    assert [one["name"] for one in sb.board(datetime.now(timezone.utc), db.all(), {}, {})["unregistered"]] == ["新的排程"]


def test_the_usage_endpoint_writes_the_run_down(db, monkeypatch):
    import hashlib
    from maya_sawa.api import market
    async def taken(**_): return 201
    monkeypatch.setattr(market, "report_token_usage_async", taken)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"k").hexdigest())
    app = FastAPI(); app.include_router(market.router)
    client, body = TestClient(app), {"sessionId": "s", "label": "同業比較", "models": [{"model": "claude-sonnet-5-5", "input": 1, "output": 1}]}
    assert client.post("/market/routine-usage", json=body).status_code == 401 and db.all() == {}
    assert client.post("/market/routine-usage", json=body, headers={"X-Market-Agent-Key": "k"}).status_code == 200
    assert list(db.all()) == ["peer-comparison"]


def test_a_busy_loop_is_written_every_ten_minutes_but_a_change_at_once(db, monkeypatch):
    written = []
    monkeypatch.setattr(schedule_log, "note", lambda schedule, ok=True: written.append(ok))
    async def rounds():
        for ok in (True, True, False, False, True):
            await schedule_log.beat("line", ok)
    asyncio.run(rounds())
    assert written == [True, False, True]


def test_a_record_that_cannot_be_written_never_stops_the_schedule(monkeypatch):
    class Broken:
        def record(self, *a): raise RuntimeError("down")
    monkeypatch.setattr(run_db, "_db", Broken())
    schedule_log.note("line")


def test_records_only_move_forward(db):
    db.record("line", True, at(12, 26, 10)); db.record("line", True, at(12, 26, 9)); db.record("line", False, at(12, 26, 8))
    assert db.all() == {"line": (at(12, 26, 10), at(12, 26, 8))}


def test_the_daily_reading_is_its_own_proof():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    reading = DailyMayaDatabase(engine)
    assert sb.from_reading(reading.activity()) == {}
    row, _ = reading.submit("2026-12-26", "內容", ["a"], at(12, 26, 8, 41).astimezone(timezone.utc))
    reading.review(row["id"], "approved", "ok", at(12, 26, 9, 5).astimezone(timezone.utc))
    reading.submit("2026-12-27", "備援", ["a"], at(12, 27, 10, 30).astimezone(timezone.utc))
    found = sb.from_reading(reading.activity())
    assert found == {"reading-draft": at(12, 26, 8, 41), "reading-review": at(12, 26, 9, 5), "reading-fallback": at(12, 26, 10, 10)}


def test_github_is_asked_once_in_half_an_hour_and_silence_is_not_a_failure(monkeypatch):
    monkeypatch.setattr(sb, "_github", {})
    asked, clock = [], [0]
    def ask(repository, file):
        asked.append(file)
        if file == "smoke.yml": raise RuntimeError("rate limit")
        return (None, at(12, 26, 14)) if file == "run-films.yml" else (at(12, 26, 11), None)
    for _ in range(2):
        found = sb.github_times(ask, lambda: clock[0])
    assert asked.count("page-check.yml") == 1 and asked.count("smoke.yml") == 2
    rows = {row["id"]: row for row in sb.board(at(12, 26, 18), {}, {}, found)["schedules"]}
    assert (rows["run-films"]["state"], rows["page-check"]["state"], rows["smoke"]["state"]) == ("failed", "ok", "unseen")


# ---------- who is told ----------

def test_only_the_owner_reads_the_board(monkeypatch):
    from maya_sawa.api import schedules
    monkeypatch.setattr(schedules, "read_board", lambda: {"schedules": []})
    app = FastAPI(); app.include_router(schedules.router)
    assert TestClient(app).get("/market/admin/schedules").status_code in (401, 403)
    app.dependency_overrides[schedules.require_manage_users_request] = lambda: {}
    assert TestClient(app).get("/market/admin/schedules").json() == {"schedules": []}


def test_the_evening_report_begins_with_what_did_not_run():
    found = sb.board(at(12, 28, 22, 40), {"peer-comparison": (at(12, 27, 16), None)}, {}, {"run-films": (None, at(12, 28, 14))})
    told = sb.missed(found)
    assert "同業比較（沒有按時跑）" in told and "跑步影片製作（失敗）" in told
    assert notice_digest.with_missed("今天完成 2 項", "• A", ["同業比較（沒有按時跑）"]) == ("今天完成 2 項，1 個排程沒跑好", "⚠️ 同業比較（沒有按時跑）\n• A")
    assert notice_digest.with_missed("今天完成 2 項", "• A", []) == ("今天完成 2 項", "• A")

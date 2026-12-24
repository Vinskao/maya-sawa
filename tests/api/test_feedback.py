"""What readers say after finishing something (docs/FEEDBACK.md): one row per person and thing, no name, address or text."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import feedback as api
from maya_sawa.databases.feedback_db import FeedbackDatabase, pseudonym

NOW = datetime(2026, 12, 25, 4, 0, tzinfo=timezone.utc)
ANN, BEN, CAT = "a" * 32, "b" * 32, "c" * 32


@pytest.fixture
def db():
    return FeedbackDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


def test_shown_then_answered_then_explained_is_one_row_and_the_last_answer_counts(db):
    assert db.record(ANN, "site", "reading", "2026-12-25", now=NOW)
    db.record(ANN, "site", "reading", "2026-12-25", "okay", now=NOW + timedelta(seconds=5))
    db.record(ANN, "site", "reading", "2026-12-25", "unclear", "hard", now=NOW + timedelta(seconds=9))
    db.record(ANN, "site", "reading", "2026-12-25", now=NOW + timedelta(hours=1))      # shown again later: the answer stays
    assert db.row_count() == 1
    found = db.summary(now=NOW + timedelta(hours=2))
    assert found["groups"] == [{"channel": "site", "kind": "reading", "shown": 1, "answered": 1, "useful": 0, "okay": 0, "unclear": 1, "likes": 0,
                                "lastAt": "2026-12-25T04:00:09+00:00"}]
    assert found["latest"] == [{"channel": "site", "kind": "reading", "target": "2026-12-25", "answer": "unclear", "reason": "hard", "votes": 1,
                                "at": "2026-12-25T04:00:09+00:00"}]


def test_a_new_answer_drops_the_reason_of_the_old_one(db):
    db.record(ANN, "site", "stock", "2330", "unclear", "hard", now=NOW)
    db.record(ANN, "site", "stock", "2330", "useful", now=NOW + timedelta(seconds=3))
    assert db.summary(now=NOW)["latest"][0] | {"at": ""} == {"channel": "site", "kind": "stock", "target": "2330", "answer": "useful", "reason": None, "votes": 1, "at": ""}


def test_channels_and_kinds_are_counted_apart_and_the_newest_comes_first(db):
    db.record(ANN, "site", "video", "intro", "useful", now=NOW)
    db.record(BEN, "line", "reading", "2026-12-25", "useful", now=NOW + timedelta(minutes=1))
    db.record(CAT, "line", "reading", "2026-12-25", "okay", now=NOW + timedelta(minutes=2))
    db.record(CAT, "youtube", "video", "abc", now=NOW + timedelta(minutes=3))          # opened, no answer
    found = db.summary(now=NOW + timedelta(minutes=5))
    assert [(row["channel"], row["shown"], row["answered"]) for row in found["groups"]] == [("youtube", 1, 0), ("line", 2, 2), ("site", 1, 1)]
    assert found["totals"] == {"shown": 4, "answered": 3, "today": 3, "lastAt": "2026-12-25T04:02:00+00:00"}


def test_counts_read_from_a_platform_replace_the_earlier_reading(db):
    db.votes("threads", "stock", "2330", "post-9", "useful", 4, now=NOW)
    db.votes("threads", "stock", "2330", "post-9", "useful", 7, now=NOW + timedelta(hours=6))
    db.votes("facebook", "stock", "2330", "post-1", "like", 3, now=NOW)
    groups = {row["channel"]: row for row in db.summary(now=NOW + timedelta(hours=7))["groups"]}
    assert groups["threads"]["useful"] == groups["threads"]["answered"] == 7
    assert groups["facebook"]["likes"] == 3 and groups["facebook"]["answered"] == 0    # a like is not an answer to our question
    assert db.votes("threads", "stock", "2330", "post-9", "okay", 0, now=NOW) is False  # nothing to keep


def test_the_test_button_goes_all_the_way_and_is_left_out_of_the_numbers(db):
    db.record(ANN, "site", "test", "palais", "useful", now=NOW)
    found = db.summary(now=NOW)
    assert found["groups"] == [] and found["latest"] == [] and found["totals"]["answered"] == 0
    assert found["lastTest"] == "2026-12-25T04:00:00+00:00"


def test_old_rows_are_outside_the_window(db):
    db.record(ANN, "site", "stock", "2330", "useful", now=NOW - timedelta(days=40))
    found = db.summary(days=30, now=NOW)
    assert found["groups"] == [] and found["totals"]["lastAt"] == "2026-11-15T04:00:00+00:00"   # when the last one came is always told


@pytest.mark.parametrize("bad", [dict(visitor="short"), dict(channel="fax"), dict(kind="portfolio"), dict(target=""), dict(target="x" * 81),
                                 dict(target="a b<script>"), dict(answer="great"), dict(reason="hard"), dict(answer="unclear", reason="free text"),
                                 dict(answer="like")])
def test_only_known_words_are_accepted(db, bad):
    row = {"visitor": ANN, "channel": "site", "kind": "stock", "target": "2330", **bad}
    with pytest.raises(ValueError):
        db.record(**row, now=NOW)
    assert db.row_count() == 0


def test_one_reader_and_one_day_cannot_fill_the_table(db):
    db.VISITOR_LIMIT, db.DAY_LIMIT = 3, 5
    assert [db.record(ANN, "site", "stock", f"{n}", now=NOW) for n in range(5)] == [True, True, True, False, False]
    assert db.record(ANN, "site", "stock", "0", "useful", now=NOW)                     # an answer to what was shown is always kept
    assert [db.record(who * 32, "site", "stock", "1", now=NOW) for who in "bcd"] == [True, True, False]


def test_a_chat_reader_becomes_a_code_that_does_not_connect_two_things():
    first = pseudonym("secret", "U1", "reading:2026-12-25")
    assert first == pseudonym("secret", "U1", "reading:2026-12-25") and "U1" not in first and len(first) == 32
    assert len({first, pseudonym("secret", "U1", "stock:2330"), pseudonym("secret", "U2", "reading:2026-12-25"), pseudonym("other", "U1", "reading:2026-12-25")}) == 4


def test_nothing_that_identifies_a_reader_has_a_column(db):
    assert db.columns() == ["id", "visitor", "channel", "kind", "target", "answer", "reason", "votes", "shown_at", "answered_at"]


# ---- the routes ----

@pytest.fixture
def web(db, monkeypatch):
    monkeypatch.setenv("MARKET_INTERNAL_SECRET", "internal")
    monkeypatch.setattr(api, "feedback_db", db)
    allowed = {"owner": False}

    async def palais():
        if not allowed["owner"]:
            raise HTTPException(status_code=403)
        return {}
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.require_palais_reader] = palais
    return TestClient(app), allowed


BODY = {"visitor": ANN, "channel": "site", "kind": "reading", "target": "2026-12-25", "answer": "useful"}


def test_only_the_frontend_server_may_write(web, db):
    client, _ = web
    assert client.post("/market/internal/feedback", json=BODY).status_code == 422
    assert client.post("/market/internal/feedback", json=BODY, headers={"X-Internal-Secret": "wrong"}).status_code == 401
    assert db.row_count() == 0
    kept = client.post("/market/internal/feedback", json=BODY, headers={"X-Internal-Secret": "internal"})
    assert kept.status_code == 200 and kept.json() == {"recorded": True} and db.row_count() == 1


@pytest.mark.parametrize("bad", [{"channel": "fax"}, {"answer": "great"}, {"answer": "like"}, {"target": ""}, {"visitor": "me"}, {"reason": "please call me"}])
def test_bad_input_is_refused(web, db, bad):
    assert web[0].post("/market/internal/feedback", json={**BODY, **bad}, headers={"X-Internal-Secret": "internal"}).status_code == 422
    assert db.row_count() == 0


def test_the_dashboard_is_for_the_palais_and_lists_every_channel_even_without_data(web, db):
    client, allowed = web
    assert client.get("/market/admin/feedback").status_code == 403
    allowed["owner"] = True
    db.record(ANN, "line", "reading", "2026-12-25", "useful")
    found = client.get("/market/admin/feedback").json()
    assert found["groups"][0]["channel"] == "line" and found["days"] == 30
    assert [row["channel"] for row in found["channels"]] == list(api.CHANNELS)
    assert {row["channel"]: row["answered"] for row in found["channels"]}["line"] == 1
    assert next(row for row in found["channels"] if row["channel"] == "podcast")["lastAt"] is None


def test_the_dashboard_tells_no_likes_yet_from_likes_that_cannot_be_read(web, monkeypatch):
    client, allowed = web
    allowed["owner"] = True
    monkeypatch.setattr(api, "_reads", lambda: {"threads": {"ok": True, "posts": 12, "at": "x", "why": None}, "facebook": {"ok": False, "posts": 0, "at": "x", "why": "permission"}})
    reads = {row["channel"]: row["read"] for row in client.get("/market/admin/feedback").json()["channels"]}
    assert reads["threads"]["ok"] is True and reads["facebook"]["why"] == "permission" and reads["podcast"] is None
    monkeypatch.setattr(api, "_reads", lambda: 1 / 0)
    assert client.get("/market/admin/feedback").status_code == 200, "without that note the numbers are still shown"


def test_the_words_are_the_same_as_on_the_website():
    """Written down again in the frontend's src/scripts/feedback/feedback.ts; a word that is missing here would be refused."""
    from maya_sawa.databases import feedback_db as words
    assert words.CHANNELS == ("site", "line", "threads", "facebook", "instagram", "linkedin", "youtube", "podcast", "email")
    assert words.KINDS == ("reading", "stock", "macro", "research", "peer", "card", "tool", "report", "article", "video", "post", "test")
    assert words.REASONS == ("long", "hard", "known", "wrong", "sound")

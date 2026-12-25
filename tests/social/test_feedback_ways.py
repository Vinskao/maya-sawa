"""How each social channel brings feedback in: a link in the text, or the likes read back (docs/FEEDBACK.md)."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.feedback_db import FeedbackDatabase
from maya_sawa.services import feedback_links
from maya_sawa.services.social import likes
from maya_sawa.services.social.meta import AuthError, Rejected
from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.post_text import SITE_LINE, build_post

NOW = datetime(2026, 12, 25, 4, tzinfo=timezone.utc)
READER = "【結論】買（維持）\n\n【給讀者】台積電這輪沒有新消息，先看下週的月營收。"


def source(content=READER, kind="stock", code="2330", **more):
    return {"id": f"{kind}:{code}:46", "productType": kind, "code": code, "revision": 46, "updatedAt": NOW.isoformat(), "content": content, **more}


# ---- links ----

def test_an_address_says_the_channel_and_the_thing():
    assert feedback_links.address("threads", "stock", "2330.46") == "https://tymultiverse.cc/feedback/threads/stock-2330.46"
    assert feedback_links.address("email", "reading", "2026-12-25", "useful").endswith("/feedback/email/reading-2026-12-25?a=useful")
    with pytest.raises(ValueError):
        feedback_links.address("fax", "stock", "2330.46")


@pytest.mark.parametrize("channel", ["threads", "facebook", "linkedin"])
def test_an_analysis_post_ends_with_one_press_of_feedback(channel):
    post = build_post(source(), channel)
    assert post.split("\n")[-2:] == [SITE_LINE, f"這篇有幫助嗎？按一下：https://tymultiverse.cc/feedback/{channel}/stock-2330.46"]
    macro = build_post(source("更新說明\n【給讀者】借錢成本沒有回頭。", "macro", "US"), channel)
    assert macro.endswith(f"/feedback/{channel}/macro-US.46")


def test_instagram_and_line_get_no_link():
    """A link in an Instagram caption cannot be pressed; LINE has buttons under the message."""
    for channel in ("instagram", "line"):
        assert "/feedback/" not in build_post(source(), channel)


def test_no_word_of_the_analysis_is_cut_for_the_link():
    long = "【結論】買\n\n【給讀者】" + "需求還在。" * 90
    post = build_post(source(long), "threads")
    assert len(post) <= 500 and "/feedback/" not in post and post == build_post(source(long), "threads")
    fits = "【結論】買\n\n【給讀者】" + "需求還在。" * 60
    assert "/feedback/threads/" in build_post(source(fits), "threads") and "需求還在。" * 60 in build_post(source(fits), "threads")


# ---- likes ----

@pytest.fixture
def engine():
    return create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


def published(outbox, key, channel, at=NOW - timedelta(days=1)):
    outbox.ensure(key, [channel], at)
    outbox.claim(key, channel, at)
    outbox.published(key, channel, f"id-{key}-{channel}", "https://example.com/p")


def test_likes_are_stored_under_the_thing_the_post_was_about(engine, monkeypatch):
    outbox, db = SocialOutbox(engine), FeedbackDatabase(engine)
    published(outbox, "stock:2330:46", "threads")
    published(outbox, "blog:oke-upgrade:1", "instagram")
    published(outbox, "service:bottom.three:1", "threads")
    published(outbox, "stock:2330:20", "threads", NOW - timedelta(days=40))
    asked = []
    monkeypatch.setattr(likes, "_read", lambda channel, post, token, client: asked.append(post) or {"likes": 3, "replies": 1})
    found = likes.refresh(outbox, db, {"threads": "t", "instagram": "i"}, NOW)
    assert "id-stock:2330:20-threads" not in asked and len(asked) == 3
    assert {(row["channel"], row["kind"], row["target"]) for row in db.summary(now=NOW)["latest"]} == {
        ("threads", "stock", "2330.46"), ("instagram", "article", "oke-upgrade"), ("threads", "post", "bottom.three")}
    assert found["threads"] == {"ok": True, "posts": 2, "at": NOW.isoformat(), "why": None}
    assert likes.status(outbox) == found


def test_a_channel_that_cannot_be_read_says_why_and_does_not_stop_the_others(engine, monkeypatch):
    outbox, db = SocialOutbox(engine), FeedbackDatabase(engine)
    for number in range(5):
        published(outbox, f"stock:233{number}:1", "facebook")
    published(outbox, "stock:2330:46", "threads")
    calls = []

    def read(channel, post, token, client):
        calls.append(channel)
        if channel == "facebook":
            raise Rejected("(#10) This endpoint requires the 'pages_read_engagement' permission")
        return {"likes": 0}
    monkeypatch.setattr(likes, "_read", read)
    found = likes.refresh(outbox, db, {"threads": "t", "facebook": "f"}, NOW)
    assert calls.count("facebook") == 1, "a missing permission is the same for every post"
    assert found["facebook"]["ok"] is False and found["facebook"]["why"] == "permission"
    assert found["threads"]["ok"] is True and found["threads"]["posts"] == 1, "read, only nobody liked it yet"
    assert found["instagram"] == {"ok": False, "posts": 0, "at": NOW.isoformat(), "why": "token"}


def test_one_deleted_post_is_skipped(engine, monkeypatch):
    outbox, db = SocialOutbox(engine), FeedbackDatabase(engine)
    published(outbox, "stock:1:1", "threads")
    published(outbox, "stock:2:1", "threads", NOW - timedelta(days=2))

    def read(channel, post, token, client):
        if "stock:1" in post:
            # Threads' own words for a deleted post, 2026-12-25: "permissions" in it is not about our access.
            raise Rejected("Unsupported get request. Object with ID '1' does not exist, cannot be loaded due to missing permissions, or does not support this operation")
        return {"likes": 1}
    monkeypatch.setattr(likes, "_read", read)
    assert likes.refresh(outbox, db, {"threads": "t"}, NOW)["threads"] == {"ok": True, "posts": 1, "at": NOW.isoformat(), "why": None}


def test_an_expired_sign_in_or_a_round_without_any_answer_is_not_called_connected(engine, monkeypatch):
    outbox, db = SocialOutbox(engine), FeedbackDatabase(engine)
    for number in range(3):
        for channel in ("threads", "instagram"):
            published(outbox, f"stock:233{number}:1", channel)
    calls = []

    def read(channel, post, token, client):
        calls.append(channel)
        raise AuthError("Session has expired") if channel == "threads" else Rejected("Please try again later")
    monkeypatch.setattr(likes, "_read", read)
    found = likes.refresh(outbox, db, {"threads": "t", "instagram": "i"}, NOW)
    assert (found["threads"]["ok"], found["threads"]["why"], calls.count("threads")) == (False, "token", 1)
    assert (found["instagram"]["ok"], found["instagram"]["why"], calls.count("instagram")) == (False, "failed", 3)


def test_a_damaged_note_is_no_status(engine):
    outbox = SocialOutbox(engine)
    outbox.set(likes.STATE, json.dumps([1]))
    assert likes.status(outbox) == {}

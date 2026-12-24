"""Four kinds of message, one rule for all senders (docs/TELEGRAM_NOTIFY.md, 2026-12-24: 「不會太亂嗎？系統化之」)."""
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.market_notification_db import MarketNotificationDatabase
from maya_sawa.services import notice_digest, telegram_notify as tn
from maya_sawa.services.market_automation import AutomationStore

TPE = timezone(timedelta(hours=8))
NOON, NIGHT = datetime(2026, 12, 24, 12, tzinfo=TPE), datetime(2026, 12, 25, 3, tzinfo=TPE)


def engine():
    return create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@pytest.fixture
def box(monkeypatch):
    """What reached Telegram, and the stores behind it."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    shared = engine()
    db, store, sent = MarketNotificationDatabase(shared), AutomationStore(shared), []
    monkeypatch.setattr(tn, "_history", lambda: db)
    monkeypatch.setattr(tn, "_claims", lambda: store)
    state = {"status": 200}

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(state["status"], json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    send = lambda kind, title, body="", now=NOON: tn.send(kind, title, body, client=client, now=now)
    return type("Box", (), {"db": db, "store": store, "sent": sent, "send": staticmethod(send), "state": state})


@pytest.mark.parametrize("kind, title, category", [
    ("attention", "IB 斷線", "action"), ("attention", "每週維護｜maya-sawa", "action"), ("update", "報告尋找｜待你上傳", "action"),
    ("news", "台股盤前摘要（367 則）", "read"), ("update", "市場 AI 分析｜台股收盤後", "read"), ("update", "新的排程", "read"),
    ("update", "每週維護｜ty-multiverse-backend", "log"), ("update", "年報主張萃取", "log"), ("update", "同業比較", "log"),
    ("update", "AI 機會池｜GPT 每週提案審核", "log"), ("update", "市場報告｜萃取主張", "log"), ("update", "LINE 每週精選已發出", "log"),
    ("update", "空頭見底了嗎？ 有人回覆", "log"), ("move", "2330 台積電 盤中下跌 5.2%", "move"),
])
def test_every_message_falls_into_one_category(kind, title, category):
    assert tn.category(kind, title) == category


def test_a_falling_price_is_not_something_to_handle():
    text = tn.format_message("move", "2330 台積電 盤中下跌 5.2%", "現價 1,000")
    assert text == "📈 市場即時｜2330 台積電 盤中下跌 5.2%\n現價 1,000\n#市場即時"
    assert tn.format_message("read", "📊 CPI 解讀（11 月）") == "📰 定時閱讀｜CPI 解讀（11 月）\n#定時閱讀"


def test_only_what_matters_now_makes_a_sound(box):
    for kind in ("attention", "move", "move_quiet", "news", "digest"):
        box.send(kind, f"t {kind}")
    assert [m["disable_notification"] for m in box.sent] == [False, False, True, True, True]
    box.sent.clear()
    box.send("attention", "夜裡", now=NIGHT)
    box.send("move", "夜裡", now=NIGHT)
    assert [m["disable_notification"] for m in box.sent] == [True, True]


def test_the_same_problem_is_told_once_a_day(box):
    first = box.send("attention", "Birch 社群發文需要處理", "Threads 失敗 3 次")
    again = box.send("attention", "Birch 社群發文需要處理", "Threads 失敗 6 次")
    other = box.send("attention", "Birch 社群發文需要處理", "Instagram 授權失效")
    assert first == other == {"sent": True} and again == {"sent": True, "reason": "already told today"}
    assert len(box.sent) == 2
    assert box.send("attention", "Birch 社群發文需要處理", "Threads 失敗 9 次", now=NOON + timedelta(days=1)) == {"sent": True}


def test_a_problem_that_could_not_be_sent_is_tried_again(box):
    box.state["status"] = 401
    assert box.send("attention", "IB 斷線")["sent"] is False
    box.state["status"] = 200
    assert box.send("attention", "IB 斷線") == {"sent": True}


def test_problems_are_still_sent_when_the_database_is_down(box, monkeypatch):
    class Broken:
        sessions = True
        def record(self, *a): raise RuntimeError("down")
    monkeypatch.setattr(tn, "_claims", lambda: Broken())
    assert box.send("attention", "資料庫連不上") == {"sent": True}


def test_work_reports_wait_for_the_evening_digest(box):
    assert box.send("update", "同業比較", "更新 2 組") == {"sent": True, "reason": "in the evening digest"}
    assert box.sent == []
    assert [(r["kind"], r["title"]) for r in box.db.recent()] == [("log", "同業比較")]


def test_a_work_report_that_cannot_be_kept_is_sent_at_once(box, monkeypatch):
    class Broken:
        def add(self, *a): raise RuntimeError("down")
    monkeypatch.setattr(tn, "_history", lambda: Broken())
    assert box.send("update", "同業比較", "更新 2 組") == {"sent": True}
    assert len(box.sent) == 1


def test_digest_merges_repeats_into_one_message():
    rows = [{"title": "同業比較", "body": "更新 1 組：A\n細節"}, {"title": "每週維護｜maya-sawa", "body": "升級 3 個套件"},
            {"title": "同業比較", "body": "更新 1 組：B"}]
    assert notice_digest.compose(rows) == ("今天完成 3 項", "• 同業比較 ×2：更新 1 組：A；更新 1 組：B\n• 每週維護｜maya-sawa：升級 3 個套件")


def test_digest_goes_out_once_an_evening_and_catches_up_after_a_missed_one(box):
    told = []
    send = lambda kind, title, body="": told.append((kind, title)) or {"sent": True}
    run = lambda now: notice_digest.run_once(now, box.store, box.db, send)
    at = lambda day, hour, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=TPE)
    box.db.add("log", "同業比較", "A", at=at(20, 15))
    assert run(at(20, 21)) is False and run(at(20, 22, 45)) is True and run(at(20, 23)) is False
    box.db.add("log", "年報主張萃取", "B", at=at(21, 10))  # nothing ran on the evening of the 21st
    box.db.add("log", "同業比較", "C", at=at(22, 10))
    assert run(at(22, 22, 45)) is True
    assert told == [("digest", "今天完成 1 項"), ("digest", "今天完成 2 項")]
    assert run(at(23, 22, 45)) is False and len(told) == 2  # a day without reports sends nothing


def test_digest_that_failed_is_tried_again(box):
    now = datetime(2026, 12, 24, 22, 45, tzinfo=TPE)
    box.db.add("log", "同業比較", "A", at=now - timedelta(hours=1))
    assert notice_digest.run_once(now, box.store, box.db, lambda *a: {"sent": False}) is False
    assert notice_digest.run_once(now, box.store, box.db, lambda *a: {"sent": True}) is True
    assert box.store.last_fired()["notice-digest"] == date(2026, 12, 24)

"""Routine notifications are kept so the owner can re-read them on the site, not only in Telegram."""
import hashlib

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.core.auth.keycloak import require_manage_users_request
from maya_sawa.databases.market_notification_db import MarketNotificationDatabase


@pytest.fixture
def db():
    return MarketNotificationDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))  # the API calls it from worker threads


def client_for(db, monkeypatch, owner=True, sent=None):
    from maya_sawa.api import market
    monkeypatch.setattr(market, "market_notification_db", db)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"k").hexdigest())
    monkeypatch.setattr(market.telegram_notify, "send",
                        lambda kind, title, body="": (sent if sent is not None else []).append(title) or {"sent": False, "reason": "not configured"})
    app = FastAPI()
    app.include_router(market.router)

    def deny():
        raise HTTPException(status_code=401, detail="no token")
    app.dependency_overrides[require_manage_users_request] = (lambda: {"sub": "owner"}) if owner else deny
    app.dependency_overrides[market.optional_owner] = (lambda: {"sub": "owner"}) if owner else (lambda: None)
    return TestClient(app)


def test_recent_returns_newest_first_with_a_stable_id_and_limit(db):
    first = db.add("update", "台股收盤後", "3008 賣→買")
    second = db.add("attention", "IB 斷線", "請重新登入")
    rows = db.recent(limit=10)
    assert [row["title"] for row in rows] == ["IB 斷線", "台股收盤後"]
    assert rows[0] == {"id": second, "kind": "attention", "title": "IB 斷線", "body": "請重新登入", "createdAt": rows[0]["createdAt"]}
    assert first != second and rows[0]["createdAt"].endswith("+00:00")
    assert len(db.recent(limit=1)) == 1


def test_keeps_only_the_latest_rows(db):
    for index in range(7):
        db.add("update", f"n{index}", "", keep=5)
    assert [row["title"] for row in db.recent(limit=50)] == ["n6", "n5", "n4", "n3", "n2"]


def test_notify_is_stored_even_when_telegram_is_not_configured(db, monkeypatch):
    sent = []
    client = client_for(db, monkeypatch, sent=sent)
    body = {"kind": "update", "title": "台股收盤後", "body": "3008 賣→買：營收年增轉正"}
    assert client.post("/market/notify", json=body).status_code == 401
    assert db.recent() == []  # an unauthenticated call stores nothing
    ok = client.post("/market/notify", json=body, headers={"x-market-agent-key": "k"})
    assert ok.status_code == 200 and sent == ["台股收盤後"]
    assert [row["body"] for row in db.recent()] == ["3008 賣→買：營收年增轉正"]


def test_stored_text_is_masked_like_the_telegram_text(db, monkeypatch):
    client = client_for(db, monkeypatch)
    secret = "123456789:" + "A" * 30
    client.post("/market/notify", json={"kind": "update", "title": "t", "body": f"key {secret}"}, headers={"x-market-agent-key": "k"})
    assert secret not in db.recent()[0]["body"]


def visit(hours=1.0):
    from datetime import datetime, timedelta, timezone
    return {"since": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()}


def test_a_visitor_reads_market_updates_but_nothing_about_the_owners_work_or_accounts(db, monkeypatch):
    db.add("update", "市場 AI 分析｜台股收盤後", "x")
    db.add("attention", "IB 斷線", "請重新登入")
    for title in ("每週維護", "年報主張萃取", "AI 機會池", "市場報告｜3 份待你貼到 ChatGPT"):
        db.add("update", title)
    public = client_for(db, monkeypatch, owner=False).get("/market/notifications", params=visit())
    assert [row["title"] for row in public.json()["notifications"]] == ["市場 AI 分析｜台股收盤後"]
    assert len(client_for(db, monkeypatch).get("/market/notifications").json()["notifications"]) == 6


def test_the_public_list_still_returns_the_limit_of_updates(db):
    for index in range(3):
        db.add("update", f"u{index}", "")
        db.add("attention", f"a{index}", "")
    assert [row["title"] for row in db.recent(limit=2, kinds=("update",))] == ["u2", "u1"]


def test_messages_sent_before_history_was_kept_are_backfilled_once(db):
    """2026-10-28: the two Telegram messages the owner had already read (the test message and the first 台股收盤後 summary)
    were sent before notifications were stored, so the bell said "no notifications"."""
    from maya_sawa.databases.market_notification_db import HISTORY_BEFORE_STORAGE
    assert db.seed_if_empty(HISTORY_BEFORE_STORAGE) == 2
    rows = db.recent()
    assert [row["title"] for row in rows] == ["市場 AI 分析｜台股收盤後", "Telegram 通知測試"]
    assert rows[0]["createdAt"] == "2026-10-27T13:25:00+00:00" and rows[1]["createdAt"] == "2026-10-27T12:17:00+00:00"
    assert "更新 17 檔" in rows[0]["body"] and "日月光 美銀 900" in rows[0]["body"]
    assert db.seed_if_empty(HISTORY_BEFORE_STORAGE) == 0            # a second start adds nothing
    other = MarketNotificationDatabase(db.sessions.kw["bind"])
    other.add("update", "新的", "")
    assert other.seed_if_empty(HISTORY_BEFORE_STORAGE) == 0         # nor does it touch a table that already has rows

def test_receipts_persist_per_keycloak_user_across_database_instances(db):
    db.mark_read('alice', ['routine:42', 'diary:2026-11-03'])
    db.mark_read('alice', ['routine:42'])
    assert set(MarketNotificationDatabase(db.sessions.kw['bind']).read_ids('alice')) == {'routine:42', 'diary:2026-11-03'}
    assert db.read_ids('bob') == []


def test_receipts_are_keyed_on_the_user_id_only_so_an_issuer_change_cannot_orphan_them(db, monkeypatch):
    """2026-10-31 moved the site to tymultiverse.cc and the Keycloak issuer URL changed with it; it may change again. The
    backend accepts a single issuer at a time, so the issuer never told two users apart. The stable user id (sub) is the key."""
    from maya_sawa.api import market
    from maya_sawa.core.auth.keycloak import require_authenticated
    monkeypatch.setattr(market, 'market_notification_db', db)
    app = FastAPI()
    app.include_router(market.router)
    client = TestClient(app)
    app.dependency_overrides[require_authenticated] = lambda: {'iss': 'https://peoplesystem.example/sso/realms/PeopleSystem', 'sub': 'alice'}
    assert client.post('/market/notification-receipts', json={'ids': ['routine:42']}).status_code == 200
    app.dependency_overrides[require_authenticated] = lambda: {'iss': 'https://tymultiverse.cc/sso/realms/PeopleSystem', 'sub': 'alice'}
    assert client.get('/market/notification-receipts').json() == {'ids': ['routine:42']}     # same user after an issuer change
    app.dependency_overrides[require_authenticated] = lambda: {'sub': 'alice'}                # an issuer claim is no longer needed
    assert client.get('/market/notification-receipts').status_code == 200
    app.dependency_overrides[require_authenticated] = lambda: {'iss': 'https://tymultiverse.cc/sso/realms/PeopleSystem'}
    assert client.get('/market/notification-receipts').status_code == 401                    # no user id: no receipts


def test_receipt_api_requires_auth_and_isolates_users(db, monkeypatch):
    from maya_sawa.api import market
    from maya_sawa.core.auth.keycloak import require_authenticated
    monkeypatch.setattr(market, 'market_notification_db', db)
    app = FastAPI()
    app.include_router(market.router)
    client = TestClient(app)
    assert client.get('/market/notification-receipts').status_code == 401
    app.dependency_overrides[require_authenticated] = lambda: {'iss': 'issuer', 'sub': 'alice'}
    assert client.post('/market/notification-receipts', json={'ids': ['routine:42']}).status_code == 200
    assert client.get('/market/notification-receipts').json() == {'ids': ['routine:42']}
    app.dependency_overrides[require_authenticated] = lambda: {'iss': 'issuer', 'sub': 'bob'}
    assert client.get('/market/notification-receipts').json() == {'ids': []}
    assert client.post('/market/notification-receipts', json={'ids': ['bad']}).status_code == 422


def test_pruning_a_notification_also_removes_the_receipts_that_point_at_it(db):
    first = db.add("update", "一", "", keep=2)
    db.add("update", "二", "", keep=2)
    db.mark_read('alice', [f'routine:{first}', 'diary:2026-11-03'])
    db.mark_read('bob', [f'routine:{first}'])
    db.add("update", "三", "", keep=2)                                  # the oldest notification is pruned
    assert db.read_ids('alice') == ['diary:2026-11-03']                  # its receipts go with it; a diary receipt cannot be checked here and stays
    assert db.read_ids('bob') == []
    third = db.recent(1)[0]["id"]
    db.mark_read('alice', [f'routine:{third}'])
    assert f'routine:{third}' in db.read_ids('alice')                    # a live notification keeps its receipt


def test_a_user_keeps_at_most_the_newest_receipts(db):
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 11, 3, tzinfo=timezone.utc)
    for number in range(5):
        db.mark_read('alice', [f'diary:day-{number}'], now=start + timedelta(minutes=number), cap=3)
    assert db.read_ids('alice') == ['diary:day-2', 'diary:day-3', 'diary:day-4']
    db.mark_read('bob', ['diary:only'], now=start, cap=3)
    assert db.read_ids('bob') == ['diary:only']                          # the cap is per user
    from maya_sawa.databases.market_notification_db import RECEIPTS_PER_USER
    assert RECEIPTS_PER_USER >= 500                                      # never smaller than the notifications a user can see


def test_a_visitor_only_sees_what_was_published_during_this_visit(db, monkeypatch):
    """2026-12-25: a returning visitor had 84 unread, and the bare address gave anybody the whole history."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    for title, hours in (("上週", 170), ("昨天以前", 25), ("造訪前", 3), ("造訪中", 1)):
        db.add("update", title, at=now - timedelta(hours=hours))
    visitor = client_for(db, monkeypatch, owner=False)
    seen = lambda **params: [row["title"] for row in visitor.get("/market/notifications", params=params).json()["notifications"]]
    assert seen(**visit(2)) == ["造訪中"]
    assert seen() == []                                                   # no visit given: nothing, not everything
    assert seen(since="2026-12-01T00:00:00Z") == ["造訪中", "造訪前"]        # never further back than a day
    assert visitor.get("/market/notifications", params={"since": "garbage"}).status_code == 422


def test_what_is_held_is_left_out_for_a_visitor_but_not_for_a_signed_in_reader(db, monkeypatch):
    from maya_sawa.services.holdings_visibility import sees_all_holdings
    db.add("update", "台股盤前摘要（1 則）", "📈 大盤回顧\n加權指數上漲\n\n💼 持股與觀察清單\n丁公司 4444：［利多］訂單")
    client = client_for(db, monkeypatch, owner=False)
    seen = lambda: client.get("/market/notifications", params=visit()).json()["notifications"][0]["body"]
    assert seen() == "📈 大盤回顧\n加權指數上漲"
    client.app.dependency_overrides[sees_all_holdings] = lambda: True
    assert "丁公司" in seen()


def test_the_owner_always_sees_the_whole_history_whatever_since_says(db, monkeypatch):
    from datetime import datetime, timezone
    db.add("update", "舊訊息", at=datetime(2026, 11, 1, tzinfo=timezone.utc))
    owner = client_for(db, monkeypatch, owner=True)
    assert len(owner.get("/market/notifications", params={"since": "2026-12-01T00:00:00Z"}).json()["notifications"]) == 1

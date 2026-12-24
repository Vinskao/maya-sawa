"""GET /market/us-watch (public) and POST /market/us-watch (agent key) — docs/US_WATCH.md."""
import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases import us_watch_db as module
from maya_sawa.databases.us_watch_db import UsWatchDatabase


def client(monkeypatch):
    from maya_sawa.api import market
    db = UsWatchDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))
    monkeypatch.setattr(module, "us_watch_db", db)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"k").hexdigest())
    sent = []
    monkeypatch.setattr(market.telegram_notify, "send", lambda kind, title, body="": sent.append((kind, title)) or {"sent": True})
    app = FastAPI()
    app.include_router(market.router)
    return TestClient(app), sent


BODY = {"symbol": "pltr", "name": "Palantir", "reason": "財報後連三日強勢，AI 軟體需求印證"}


def test_a_nomination_needs_the_agent_key(monkeypatch):
    web, sent = client(monkeypatch)
    assert web.post("/market/us-watch", json=BODY).status_code == 401
    assert web.post("/market/us-watch", json=BODY, headers={"x-market-agent-key": "wrong"}).status_code == 401
    assert sent == []


def test_a_nomination_enters_once_is_announced_and_is_public(monkeypatch):
    web, sent = client(monkeypatch)
    first = web.post("/market/us-watch", json=BODY, headers={"x-market-agent-key": "k"}).json()
    again = web.post("/market/us-watch", json=BODY, headers={"x-market-agent-key": "k"}).json()
    assert first["entered"] is True and again["entered"] is False
    assert len(sent) == 1 and "PLTR Palantir" in sent[0][1] and sent[0][0] == "move_quiet"
    watching = web.get("/market/us-watch").json()["watching"]
    assert {row["symbol"] for row in watching} == {"AVGO", "PLTR"}
    pltr = next(row for row in watching if row["symbol"] == "PLTR")
    assert "AI 軟體" in pltr["reason"] and pltr["expiresAt"]


def test_bad_symbols_and_short_reasons_are_rejected(monkeypatch):
    web, _ = client(monkeypatch)
    headers = {"x-market-agent-key": "k"}
    assert web.post("/market/us-watch", json={**BODY, "symbol": "2330"}, headers=headers).status_code == 422
    assert web.post("/market/us-watch", json={**BODY, "reason": "強"}, headers=headers).status_code == 422

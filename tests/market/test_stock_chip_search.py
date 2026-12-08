import json
import hashlib

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api import market
from maya_sawa.services import news_digest
from maya_sawa.services.news_digest import gemini_summary


@pytest.mark.parametrize("grounded", [False, True])
def test_stock_search_requires_attributed_google_results(grounded):
    candidate = {"content": {"parts": [{"text": "TWSE 原始資料"}]}}
    if grounded:
        candidate["groundingMetadata"] = {
            "groundingChunks": [{"web": {"uri": "https://www.twse.com.tw/"}}],
            "groundingSupports": [{"groundingChunkIndices": [0]}],
        }

    def handler(request):
        assert json.loads(request.content)["tools"] == [{"google_search": {}}]
        return httpx.Response(200, json={"candidates": [candidate]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = gemini_summary("6526", "test-key", client, search=True, require_grounding=True)
    assert result == ("TWSE 原始資料" if grounded else None)


def test_stock_search_endpoint_limits_calls_and_requires_agent_key(monkeypatch):
    app = FastAPI()
    app.include_router(market.router)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"test-agent").hexdigest())
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    calls = []
    monkeypatch.setattr(news_digest, "find_stock_chip_sources",
                        lambda codes, day, key: calls.append((codes, day.isoformat())) or "官方資料")
    body = {"codes": ["6526", "6526"], "asOf": "2026-12-07"}
    headers = {"x-market-agent-key": "test-agent"}
    with TestClient(app) as client:
        assert client.post("/market/stock-chip-search", json=body).status_code == 401
        for invalid in (["3037"], ["6526", "2330", "2454"]):
            assert client.post("/market/stock-chip-search", json={**body, "codes": invalid},
                               headers=headers).status_code == 422
        assert client.post("/market/stock-chip-search", json=body, headers=headers).json() == {
            "status": "ok", "leads": "官方資料",
        }
        monkeypatch.delenv("GEMINI_API_KEY")
        assert client.post("/market/stock-chip-search", json=body, headers=headers).json() == {
            "status": "unavailable", "leads": None,
        }
    assert calls == [(["6526"], "2026-12-07")]


def test_daily_comparison_uses_verified_evidence_before_publication(monkeypatch):
    app = FastAPI()
    app.include_router(market.router)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"test-agent").hexdigest())
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    evidence = {"6526": "融資 1300 張；可交易浮額無資料", "3529": "融券無資料；收盤量 885 張"}
    body = {"codes": ["6526", "3529"], "asOf": "2026-12-07", "evidence": evidence}
    headers = {"x-market-agent-key": "test-agent"}
    calls = []
    monkeypatch.setattr(news_digest, "analyze_stock_chips", lambda data, day, key: calls.append(
        (data, day.isoformat())) or "融資槓桿降溫，軋空待證。")
    with TestClient(app) as client:
        endpoint = "/market/stock-chip-search"
        assert client.post(endpoint, json=body).status_code == 401
        for invalid in ({"6526": "只有一檔"}, {**evidence, "3529": "x" * 3001}):
            assert client.post(endpoint, json={**body, "evidence": invalid}, headers=headers).status_code == 422
        assert client.post(endpoint, json=body, headers=headers).json() == {
            "status": "ok", "analysis": "融資槓桿降溫，軋空待證。",
        }
    assert calls == [(evidence, "2026-12-07")]


def test_a_long_review_is_cut_at_a_line_and_logged_instead_of_dropped(monkeypatch, caplog):
    long = "\n".join(f"第{i}行 " + "字" * 100 for i in range(60))
    monkeypatch.setattr(news_digest, "gemini_summary", lambda prompt, key, client: long)
    with caplog.at_level("WARNING"):
        result = news_digest.analyze_stock_chips({"6526": "x"}, __import__("datetime").date(2026, 12, 7), "k")
    assert result and len(result) <= news_digest.REVIEW_MAX_CHARS and result.endswith("（Gemini 回覆過長，已截斷）")
    assert "truncated" in caplog.text


def test_review_mode_stops_at_the_daily_cap_so_other_gemini_jobs_keep_their_quota(monkeypatch):
    app = FastAPI()
    app.include_router(market.router)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"test-agent").hexdigest())
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    monkeypatch.setenv("STOCK_REVIEW_DAILY_LIMIT", "2")
    market._REVIEW_USAGE.clear()
    calls = []
    monkeypatch.setattr(news_digest, "analyze_stock_chips", lambda evidence, day, key: calls.append(1) or "複核")
    body = {"codes": ["6526"], "asOf": "2026-12-07", "evidence": {"6526": "資料"}}
    with TestClient(app) as client:
        statuses = [client.post("/market/stock-chip-search", json=body, headers={"X-Market-Agent-Key": "test-agent"}).json()["status"]
                    for _ in range(3)]
    assert statuses == ["ok", "ok", "limited"] and len(calls) == 2

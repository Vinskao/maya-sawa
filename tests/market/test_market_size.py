from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.market_size_db import MarketSizeDatabase, size_line, validate_market

CCL = {
    "id": "ccl", "name": {"zh": "CCL 銅箔基板", "en": "Copper clad laminate"}, "groupId": "pcb-electronics",
    "recordCodes": ["2383", "6274"],
    "estimate": {"year": 2025, "value": 18.0, "currency": "USD", "unit": "billion", "forecastYear": 2030, "forecastValue": 29.0,
                 "cagrPct": 10.0, "sourceName": "Prismark", "sourceUrl": "https://example.com/prismark-ccl", "sourceDate": "2026-03-01",
                 "note": "含高頻高速材料"},
}


def _db():
    return MarketSizeDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


def test_rejects_estimates_without_a_source_or_with_bad_numbers():
    validate_market(CCL)
    for broken in (
        {**CCL, "estimate": {**CCL["estimate"], "sourceUrl": "http://insecure"}},
        {**CCL, "estimate": {**CCL["estimate"], "sourceUrl": ""}},
        {**CCL, "estimate": {**CCL["estimate"], "value": -1}},
        {**CCL, "estimate": {**CCL["estimate"], "year": 1990}},
        {**CCL, "estimate": {**CCL["estimate"], "sourceDate": "someday"}},
        {**CCL, "recordCodes": ["bad code"]},
        {**CCL, "id": "Not A Slug"},
    ):
        with pytest.raises(ValueError):
            validate_market(broken)


def test_saves_markets_and_finds_them_by_stock():
    db = _db()
    saved = db.save(CCL, "agent", now=datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert saved["latest"]["value"] == 18.0
    assert [m["id"] for m in db.markets_for("2383")] == ["ccl"]
    assert db.markets_for("2330") == []


def test_keeps_every_estimate_and_shows_the_revision():
    db = _db()
    db.save(CCL, "agent", now=datetime(2026, 6, 1, tzinfo=timezone.utc))
    revised = {**CCL, "estimate": {**CCL["estimate"], "value": 19.5, "sourceDate": "2026-11-01"}}
    market = db.save(revised, "agent", now=datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert market["latest"]["value"] == 19.5
    assert market["previous"]["value"] == 18.0
    same = db.save(revised, "agent", now=datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert same["estimateCount"] == 2  # the same estimate twice is not a new revision


def test_size_line_reads_like_a_sentence():
    market = _db().save(CCL, "agent")
    assert size_line(market) == ("CCL 銅箔基板：2025 年約 180 億美元，預估 2030 年 290 億美元（年複合成長 10%）"
                                 "｜Prismark，2026-03-01")


def test_api_lists_markets_of_a_stock_with_their_lines(monkeypatch):
    import asyncio
    from maya_sawa.api import market as api
    db = _db()
    db.save(CCL, "agent")
    monkeypatch.setattr(api, "market_size_db", db, raising=False)
    import maya_sawa.databases.market_size_db as module
    monkeypatch.setattr(module, "market_size_db", db)
    result = asyncio.run(api.list_market_sizes(code="2383"))
    assert result["markets"][0]["id"] == "ccl"
    assert result["markets"][0]["line"].startswith("CCL 銅箔基板：2025 年約 180 億美元")


def test_crypto_market_size_round_trips_through_the_api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from maya_sawa.api import market as api
    from maya_sawa.databases import market_size_db as module

    monkeypatch.setattr(module, "market_size_db", _db())
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.analysis_editor] = lambda: "test-agent"
    client = TestClient(app)
    route = "/market/dashboard/market-sizes"
    assert client.get(route, params={"code": "BTC-CRYPTO"}).json() == {"markets": []}
    body = {
        "id": "global-crypto-market-cap",
        "name": {"zh": "全球加密貨幣總市值", "en": "Global crypto market capitalization"},
        "recordCodes": ["BTC-CRYPTO"],
        "estimate": {
            "year": 2026,
            "value": 2.96,
            "currency": "USD",
            "unit": "trillion",
            "sourceName": "CoinGecko",
            "sourceUrl": "https://www.coingecko.com/research/publications/2026-q3-crypto-industry-report",
            "sourceDate": "2026-09-30",
        },
    }
    assert client.put(f"{route}/{body['id']}", json=body).status_code == 200
    result = client.get(route, params={"code": "BTC-CRYPTO"})
    assert result.status_code == 200
    assert result.json()["markets"][0]["recordCodes"] == ["BTC-CRYPTO"]
    assert result.json()["markets"][0]["latest"]["sourceDate"] == "2026-09-30"
    assert client.get(route, params={"code": "BTC-UNKNOWN"}).status_code == 422
    assert client.put(f"{route}/{body['id']}", json={**body, "recordCodes": ["BTC-UNKNOWN"]}).status_code == 422

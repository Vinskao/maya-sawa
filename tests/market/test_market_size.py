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

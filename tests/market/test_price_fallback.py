"""Free second sources for prices (docs/DATA_SOURCES.md)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.price_bars_db import PriceBarsDatabase
from maya_sawa.services import price_fallback as pf

UTC = timezone.utc
TUESDAY_US_SESSION = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)   # 13:00 New York, 03:00 Tokyo


def chart(stamps, closes, price, at, volume=None):
    return {"chart": {"result": [{"meta": {"regularMarketPrice": price, "regularMarketTime": at, "currency": "JPY"}, "timestamp": stamps,
            "indicators": {"quote": [{"close": closes, "open": closes, "high": closes, "low": closes, "volume": volume or closes}]}}]}}


def test_a_session_without_a_close_yet_takes_the_last_price():
    # Real shape of ^N225 on 2026-12-22 after the Tokyo close: Yahoo left that day's close empty.
    parsed = pf.parse_chart(chart([1797811200, 1797897600], [61438.76, None], 61013.6, 1797921902), "JP")
    assert [(b["date"], b["close"]) for b in parsed["bars"]] == [("2026-12-21", 61438.76), ("2026-12-22", 61013.6)]
    assert parsed["bars"][-1]["high"] == 61013.6
    assert parsed["quote"]["changePercent"] == -0.69


def test_yahoo_failure_falls_back_to_fred_for_an_index_and_finmind_for_taiwan(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "secret-key")

    def get(url, params=None):
        if "yahoo" in url:
            raise RuntimeError("blocked")
        if "stlouisfed" in url:
            assert params["series_id"] == "NASDAQSOX"
            return {"observations": [{"date": "2026-12-18", "value": "."}, {"date": "2026-12-21", "value": "10125.62"}]}
        return {"data": [{"date": "2026-12-21", "open": 1, "max": 3, "min": 1, "close": 2, "Trading_Volume": 9}]}

    assert pf.fetch("US", "US_SOX", get) == ("FRED", {"bars": [{"date": "2026-12-21", "close": 10125.62}], "quote": None})
    source, payload = pf.fetch("TW", "2330", get)
    assert source == "FinMind" and payload["bars"][0]["high"] == 3
    with pytest.raises(RuntimeError) as failed:
        pf.fetch("US", "NVDA", get)
    assert "secret" not in str(failed.value)


def test_live_instruments_refresh_in_session_and_others_once_after_the_close():
    now = TUESDAY_US_SESSION
    assert pf.is_due("US", True, now - timedelta(minutes=10), now)
    assert not pf.is_due("US", True, now - timedelta(minutes=5), now)
    assert not pf.is_due("US", False, now - timedelta(minutes=30), now)            # a report stock waits for the close
    after = datetime(2026, 12, 22, 21, 30, tzinfo=UTC)
    assert pf.is_due("US", False, now, after)
    assert not pf.is_due("US", True, after, after + timedelta(hours=2))
    assert not pf.is_due("US", True, datetime(2026, 12, 18, 22, 0, tzinfo=UTC), datetime(2026, 12, 20, 12, 0, tzinfo=UTC))  # Sunday


def test_the_newer_quote_wins():
    item = {"code": "6857", "name": "Advantest"}
    old = {"close": 25865, "timestamp": "2026-11-17T02:08:03+00:00", "name": "ADVANTEST CORP"}
    stored = {"source": "Yahoo Finance", "fetchedAt": "x", "quote": {"close": 26000, "timestamp": "2026-12-22T06:30:00+00:00"}}
    merged = pf.newer_quote(old, stored, item)
    assert merged["close"] == 26000 and merged["quoteSource"] == "Yahoo Finance" and merged["name"] == "ADVANTEST CORP"
    live = {"close": 26100, "timestamp": "2026-12-22T06:31:00+00:00"}
    assert pf.newer_quote(live, stored, item) is live
    assert pf.newer_quote(live, None, item) is live
    assert pf.newer_quote(None, stored, item)["symbol"] == "6857"


def test_daily_bars_fill_missing_days_and_survive_a_split():
    broker = [{"date": "2026-10-27", "close": 100.0}, {"date": "2026-10-28", "close": 101.0}]
    stored = {"source": "Yahoo Finance", "bars": [{"date": "2026-10-28", "close": 101.2}, {"date": "2026-10-29", "close": 102.0}]}
    merged = pf.merge_daily(broker, stored)
    assert [b["close"] for b in merged] == [100.0, 101.0, 102.0] and "source" not in merged[1]
    split = {"source": "Yahoo Finance", "bars": [{"date": "2026-10-27", "close": 50.0}, {"date": "2026-10-28", "close": 50.5}]}
    assert [b["close"] for b in pf.merge_daily(broker, split)] == [50.0, 50.5]
    assert pf.merge_daily(broker, None) == broker


def test_report_codes_keep_their_market():
    assert pf.report_instruments(["2330", "NVDA-US", "6857-JP", "AAPL", "ANT", "SPACEX", "00878", "x y"]) == {("TW", "2330"), ("US", "NVDA"), ("US", "AAPL"), ("JP", "6857")}


def test_one_round_stores_everything_due_and_one_failure_stops_nothing():
    db = PriceBarsDatabase(create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}))
    calls = []

    def fetcher(market, code):
        calls.append((market, code))
        if code == "BAD":
            raise RuntimeError("down")
        return "Yahoo Finance", {"bars": [{"date": "2026-12-22", "close": 1.0}], "quote": None}

    service = pf.PriceFallback(db, fetcher, pause=0)
    counts = service.refresh({("JP", "6857")}, {("US", "BAD"), ("US", "NVDA")}, TUESDAY_US_SESSION)
    assert counts == {"saved": len(pf.INDICES) + 2, "failed": 1}
    assert service.read([("US", "NVDA")])[("US", "NVDA")]["source"] == "Yahoo Finance"
    calls.clear()
    service.refresh({("JP", "6857")}, {("US", "BAD"), ("US", "NVDA")}, datetime.now(UTC))
    assert ("US", "BAD") not in calls                                              # waits before trying again


def test_the_index_card_shows_the_session_price_with_its_time():
    from maya_sawa.services.trend_turn import market_row
    days = [(datetime(2025, 12, 1) + timedelta(days=i)).date().isoformat() for i in range(250)]
    closes = {day: 100.0 for day in days}
    recent = {"source": "Yahoo Finance", "bars": [{"date": "2026-12-22", "close": 90.0}], "quote": {"timestamp": "2026-12-22T18:00:00+00:00"}}
    row = market_row("US_SOX", "費城半導體", "SOX", closes, recent)
    assert (row["date"], row["close"], row["side"], row["quotedAt"]) == ("2026-12-22", 90.0, "bear", "2026-12-22T18:00:00+00:00")
    assert row["live"] is True
    recent["quote"]["timestamp"] = "2026-12-22T21:15:00+00:00"
    assert market_row("US_SOX", "費城半導體", "SOX", closes, recent)["live"] is False
    assert market_row("US_SOX", "費城半導體", "SOX", closes, None)["quotedAt"] is None


def test_the_macro_series_keeps_its_history_when_yahoo_fails(monkeypatch):
    import json
    from maya_sawa.services import market_macro as mm

    def request_free(*args, **kwargs):
        raise RuntimeError("blocked")

    monkeypatch.setattr(mm, "FRED_KEY", "k")
    monkeypatch.setattr(mm, "_request_free_cached", request_free)
    monkeypatch.setattr(mm, "_request", lambda url: (200, json.dumps({"observations": [
        {"date": "2026-12-18", "value": "1"}, {"date": "2026-12-21", "value": "10125.62"}]}).encode()))
    monkeypatch.setattr(mm.market_macro_db, "reserve_source_call", lambda *a, **k: 1)
    monkeypatch.setattr(mm.market_macro_db, "finish_source_call", lambda *a, **k: None)
    monkeypatch.setattr(mm._macro_local_cache, "get", lambda key: {"history": [{"period": "2026-12-18", "value": "10194.41"}]})
    rows, source, url, _ = mm.MarketMacroService()._yahoo_or_fred("US_SOX", "^SOX")
    assert {r["period"]: str(r["value"]) for r in rows} == {"2026-12-18": "10194.41", "2026-12-21": "10125.62"}
    assert "FRED" in source and url.endswith("/NASDAQSOX")
    with pytest.raises(RuntimeError):
        mm.MarketMacroService()._yahoo_or_fred("COMEX_GOLD_USD", "GC=F")

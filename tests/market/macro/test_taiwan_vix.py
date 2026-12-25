"""2026-12-25: the exchange's website refuses programs, so the Taiwan VIX is estimated from its open data.

The expected numbers are the exchange's own closes. `txo_settlements.json` holds real TXO settlement prices, call then put.
"""
import json
from datetime import date, datetime
from pathlib import Path

import pytest

from maya_sawa.services import market_history_collector, market_macro, taiwan_vix

TAIFEX = Path(__file__).parents[2] / "fixtures" / "taifex"
OPEN_DATA = json.loads((TAIFEX / "open_data_txo_2026-12-24.json").read_text(encoding="utf-8"))
SETTLEMENTS = json.loads((TAIFEX / "txo_settlements.json").read_text(encoding="utf-8"))


def books(day):
    return {month: {float(strike): {"C": call or 0, "P": put or 0} for strike, (call, put) in strikes.items()}
            for month, strikes in SETTLEMENTS[day].items()}


def test_open_data_gives_the_day_and_monthly_contracts_only():
    day, found = taiwan_vix.settlement_books(OPEN_DATA)
    assert day == date(2026, 12, 24) and sorted(found) == ["202701", "202702"]      # weeklies and the night session are out
    assert found["202701"][38000.0] == {"C": 1640, "P": 1360}


def test_the_estimate_is_close_to_the_exchange_on_the_same_day():
    day, found = taiwan_vix.settlement_books(OPEN_DATA)
    assert taiwan_vix.estimate(day, found) == pytest.approx(37.89, abs=0.1)


@pytest.mark.parametrize("day,official", [
    ("2026-12-11", 42.69),      # five days before the near expiry: near and next, weighted
    ("2026-11-17", 49.54),      # one day before it: the exchange has already moved on to the next two months
    ("2026-12-17", 37.60),      # the near month is 34 days away: used alone, never extrapolated
])
def test_the_estimate_follows_the_exchange_through_the_monthly_changeover(day, official):
    assert taiwan_vix.estimate(date.fromisoformat(day), books(day)) == pytest.approx(official, abs=0.1)


def test_no_number_is_made_up_from_too_little():
    day, found = taiwan_vix.settlement_books(OPEN_DATA)
    assert taiwan_vix.estimate(day, {"202701": found["202701"]}) is None             # one month is not enough
    thin = {month: dict(list(strikes.items())[:3]) for month, strikes in found.items()}
    assert taiwan_vix.estimate(day, thin) is None
    assert taiwan_vix.settlement_books([]) == (None, {})


def test_each_trading_day_is_worked_out_once():
    at = lambda day, hour: datetime(2026, 12, day, hour)
    assert not taiwan_vix.due("2026-12-23", at(24, 17))        # today's prices are not published yet
    assert taiwan_vix.due("2026-12-23", at(24, 18))
    assert not taiwan_vix.due("2026-12-24", at(24, 23))
    assert not taiwan_vix.due("2026-12-25", at(27, 20))        # Sunday: Friday's is there
    assert taiwan_vix.due(None, at(24, 9))


@pytest.fixture
def service(monkeypatch):
    cache = market_macro.LocalTTLCache(max_entries=8)
    monkeypatch.setattr(market_macro, "_macro_local_cache", cache)
    cache.set("series:TW_VIX", {"code": "TW_VIX", "history": [{"period": "2026-12-23", "value": "39.16"}]}, 3600)
    made = market_macro.MarketMacroService()
    made.asked, made.saved, made.resting = [], [], False
    monkeypatch.setattr(market_history_collector, "_taifex_open_data", lambda page: made.asked.append(page) or OPEN_DATA)
    db = market_macro.market_macro_db
    monkeypatch.setattr(db, "reserve_source_call", lambda *args, **kwargs: 1)
    monkeypatch.setattr(db, "finish_source_call", lambda *args, **kwargs: None)
    monkeypatch.setattr(db, "failed_within", lambda source, seconds: made.resting)
    monkeypatch.setattr(made, "_cache_free_series", lambda rows, *args, **kwargs: made.saved.extend(rows) or len(rows))
    return made


def test_the_day_is_added_after_the_official_history(service):
    service._fetch_tw_vix(now=datetime(2026, 12, 24, 19))
    assert service.asked == ["DailyMarketReportOpt"]
    assert [row["period"] for row in service.saved] == ["2026-12-23", "2026-12-24"]
    assert service.saved[0]["value"] == "39.16" and float(service.saved[1]["value"]) == pytest.approx(37.89, abs=0.1)


def test_nothing_is_asked_when_the_day_is_there_or_the_source_just_failed(service):
    assert service._fetch_tw_vix(now=datetime(2026, 12, 24, 9)) == 0
    service.resting = True
    assert service._fetch_tw_vix(now=datetime(2026, 12, 24, 19)) == 0
    assert service.asked == []


def test_an_official_close_is_never_replaced_by_the_estimate(service):
    market_macro._macro_local_cache.set("series:TW_VIX", {"code": "TW_VIX", "history": [
        {"period": "2026-12-24", "value": "37.89"}]}, 3600)
    service._fetch_tw_vix(now=datetime(2026, 12, 25, 19))
    assert [(row["period"], row["value"]) for row in service.saved] == [("2026-12-24", "37.89")]

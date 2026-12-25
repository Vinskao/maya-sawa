"""TAIEX futures roll cost: next-month minus near-month spread above fair carry (台指期轉倉超額價差).

2026-10-29: the owner wants a "are futures expensive right now" gauge next to margin balance, turnover and VIX. The raw
calendar spread mostly reflects carry: interest on the near-month price minus the dividend points that go ex between
the two expiries (June to September dividends make it deeply negative every year). The excess spread removes both:

    fair  = F_near * r * days / 365 - D,   excess = (F_next - F_near) - fair

D is the index points of cash dividends going ex in (near expiry, next expiry]: cash per share x shares issued /
index divisor, where divisor = listed market value / TAIEX. Fixtures are real 2026-10 TAIFEX, TWSE and open-data
responses, trimmed as described in each file.
"""
import json
from datetime import date
from pathlib import Path

import pytest

from maya_sawa.services import futures_roll

TWSE = Path(__file__).parents[1] / "fixtures" / "twse"
TAIFEX = Path(__file__).parents[1] / "fixtures" / "taifex"
SHARES = futures_roll.parse_shares(json.loads((TWSE / "t187ap03_L_2026-10-28.json").read_text(encoding="utf-8")))
PRICES = json.loads((TWSE / "mi_index_2026-10-28.json").read_text(encoding="utf-8"))
PAST = json.loads((TWSE / "twt49u_2025-10-01_2026-10-28.json").read_text(encoding="utf-8"))
UPCOMING = json.loads((TWSE / "twt48u_2026-10-29.json").read_text(encoding="utf-8"))
OPEN_DATA = json.loads((TAIFEX / "open_data_fut_2026-12-24.json").read_text(encoding="utf-8"))
OCTOBER = {date(2026, 10, 28): {"202611": 47249.0, "202612": 47371.0}}


def test_expiries_are_the_third_wednesday():
    assert futures_roll.third_wednesday(2026, 11) == date(2026, 11, 18)
    assert futures_roll.third_wednesday(2026, 12) == date(2026, 12, 16)
    assert futures_roll.third_wednesday(2026, 7) == date(2026, 7, 15)


def test_settlements_keep_regular_session_monthly_contracts_only():
    # Spread orders ("202701/202702"), the after-hours session ("NULL") and other products are dropped.
    assert futures_roll.parse_open_settlements(OPEN_DATA) == {date(2026, 12, 24): {
        "202701": 38287, "202702": 38434, "202703": 38581, "202706": 38959, "202709": 38854, "202712": 39206}}


def test_the_index_divisor_is_listed_market_value_over_taiex():
    # 1,386 closes x shares issued for every listed company = NT$154.1 trillion; TAIEX 47,035.58 on 2026-10-28.
    divisor = futures_roll.index_divisor(PRICES, SHARES)
    assert round(divisor / 1e6) == 3277


def test_dividend_points_count_cash_dividends_going_ex_inside_the_window():
    dividends = futures_roll.parse_past_dividends(PAST)
    # Only cash rows (息). 權 has no cash; 權息 mixes stock and cash in one number, so it cannot be split and is left out.
    assert {code for _, code, _ in dividends} == {"2330", "2382"}
    divisor = futures_roll.index_divisor(PRICES, SHARES)
    # 廣達 2382: NT$15.6 x 3,862,964,447 shares went ex on 7/16, inside (7/15, 8/19].
    july = futures_roll.dividend_points(dividends, SHARES, divisor, date(2026, 7, 15), date(2026, 8, 19))
    assert july == pytest.approx(15.6 * SHARES["2382"] / divisor)
    # TSMC went ex on 6/11, before the June expiry (6/17): not in the June-July window; ex on the near expiry is excluded too.
    assert futures_roll.dividend_points(dividends, SHARES, divisor, date(2026, 6, 11), date(2026, 7, 15)) == 0


def test_announced_dividends_skip_placeholders_rights_issues_and_etfs():
    upcoming = futures_roll.parse_upcoming_dividends(UPCOMING)
    codes = {code for _, code, _ in upcoming}
    assert "6165" in codes and "3563" in codes            # 浪凡 NT$5 on 11/2, 牧德 NT$1 on 10/29
    assert "2025" not in codes                             # 權: a rights issue, no cash
    assert "00940" not in codes                            # 「待公告實際收益分配金額」 placeholder
    assert next(cash for day, code, cash in upcoming if code == "6165") == 5.0


def test_excess_spread_on_2026_10_28():
    rows = futures_roll.roll_rows(OCTOBER, [], SHARES, 3.277e9, lambda day: 2.0)
    row = next(item for item in rows if item["period"] == "2026-10-28")
    # Nov (11/18) to Dec (12/16) is 28 days; no listed dividends in it. fair = 47,249 x 2% x 28/365 = 72.49.
    assert row["spread"] == 122
    assert row["fair"] == pytest.approx(72.49, abs=0.01)
    assert row["excess"] == pytest.approx(49.51, abs=0.01)
    assert row["nearMonth"] == "202611" and row["nextMonth"] == "202612"


def test_dividends_in_the_window_raise_the_excess_by_their_points():
    dividends = [(date(2026, 12, 1), "2330", 7.0)]
    rows = futures_roll.roll_rows(OCTOBER, dividends, SHARES, 3.277e9, lambda day: 2.0)
    row = next(item for item in rows if item["period"] == "2026-10-28")
    points = 7.0 * SHARES["2330"] / 3.277e9
    assert row["dividendPoints"] == pytest.approx(points)
    assert row["excess"] == pytest.approx(49.51 + points, abs=0.01)


def test_a_day_without_a_next_month_settlement_is_skipped():
    days = {date(2026, 10, 28): {"202611": 47249.0}}
    assert futures_roll.roll_rows(days, [], SHARES, 3.277e9, lambda day: 2.0) == []


@pytest.fixture
def service(monkeypatch):
    """The service with one stored day, a policy rate, and the exchange's open data answering for 2026-12-24."""
    from maya_sawa.services import market_history_collector, market_macro
    cache = market_macro.LocalTTLCache(max_entries=64)
    monkeypatch.setattr(market_macro, "_macro_local_cache", cache)
    cache.set("series:CBC_REDISCOUNT", {"code": "CBC_REDISCOUNT", "history": [{"period": "2024-03-22", "value": "2.000"}]}, 3600)
    cache.set("series:TX_CALENDAR_SPREAD", {"code": "TX_CALENDAR_SPREAD", "fetchedAt": "2026-12-23T00:00:00+00:00",
              "history": [{"period": "2026-12-23", "value": "164.00"}]}, 3600)
    cache.set("series:TX_CONTRACT_SETTLEMENTS", {"code": "TX_CONTRACT_SETTLEMENTS",
              "history": [{"period": "2026-12-23", "contracts": {"202701": 37364.0}}]}, 3600)

    def fake_get(key, url, ttl_seconds=0, extra_headers=None):
        if "t187ap03_L" in url:
            return 200, (TWSE / "t187ap03_L_2026-10-28.json").read_bytes()
        payload = PRICES if "MI_INDEX" in url else PAST if "TWT49U" in url else UPCOMING
        return 200, json.dumps(payload, ensure_ascii=False).encode()

    made = market_macro.MarketMacroService()
    made.asked, made.saved, made.persisted, made.finished, made.refused = [], [], [], [], False
    monkeypatch.setattr(market_macro, "_request_free_cached", fake_get)
    monkeypatch.setattr(market_history_collector, "_taifex_open_data", lambda page: made.asked.append(page) or OPEN_DATA)
    db = market_macro.market_macro_db
    monkeypatch.setattr(db, "save_cached_series", lambda entries: made.persisted.extend(entries))
    monkeypatch.setattr(db, "reserve_source_call", lambda *args, **kwargs: 1)
    monkeypatch.setattr(db, "finish_source_call", lambda run, status, *args, **more: made.finished.append((status, more.get("detail"))))
    monkeypatch.setattr(db, "failed_within", lambda source, seconds: made.refused and (source, seconds) == ("TAIFEXRoll", 6 * 3600))
    monkeypatch.setattr(made, "_cache_free_series", lambda rows, *args, **kwargs: made.saved.extend(rows) or len(rows))
    return made


def test_one_request_adds_the_latest_day_to_what_is_stored(service):
    from maya_sawa.services import market_macro
    service._fetch_tx_roll_spread(today=date(2026, 12, 25))
    assert service.asked == ["DailyMarketReportFut"]
    by = {(row["code"], row["period"]): row["value"] for row in service.saved}
    assert by[("TX_CALENDAR_SPREAD", "2026-12-23")] == "164.00"            # kept: open data has only the latest day
    assert by[("TX_CALENDAR_SPREAD", "2026-12-24")] == "147.00"            # the website's file gave the same two numbers
    assert float(by[("TX_ROLL_EXCESS_SPREAD", "2026-12-24")]) == pytest.approx(88.26, abs=0.01)
    # 2026-11-14: every contract month's settlement is kept, so a stock future can use the same-month TX.
    contracts = market_macro.tx_contract_settlements()
    assert contracts["2026-12-23"] == {"202701": 37364.0} and len(contracts["2026-12-24"]) == 6
    assert service.persisted[-1]["code"] == "TX_CONTRACT_SETTLEMENTS"


def test_a_failure_rests_six_hours_without_asking(service):
    service.refused = True
    assert service._fetch_tx_roll_spread(today=date(2026, 12, 25)) == 0
    assert service.asked == [] and service.finished == []


def test_the_service_waits_for_the_policy_rate(monkeypatch):
    from maya_sawa.services import market_macro
    monkeypatch.setattr(market_macro, "_macro_local_cache", market_macro.LocalTTLCache(max_entries=8))
    with pytest.raises(RuntimeError, match="cbc_rediscount_rate_missing"):
        market_macro.MarketMacroService()._fetch_tx_roll_spread(today=date(2026, 10, 29))


def test_roll_series_are_defined_for_the_dashboard():
    from maya_sawa.services import market_macro
    assert market_macro.TX_ROLL_SERIES["TX_ROLL_EXCESS_SPREAD"][1:] == ("TAIEX points", "daily")
    assert market_macro.TX_ROLL_SERIES["TX_CALENDAR_SPREAD"][1:] == ("TAIEX points", "daily")
    assert {"TX_ROLL_EXCESS_SPREAD", "TX_CALENDAR_SPREAD"} <= market_macro.FREE_CACHE_CODES

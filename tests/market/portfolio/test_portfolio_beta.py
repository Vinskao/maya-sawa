"""2026-12-28: with an index short on, how much of the market exposure is gone. Made-up amounts; the repository is public."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from maya_sawa.services import portfolio_beta as pb
from maya_sawa.services.ibkr_market import merge_ibkr_into_portfolio
from maya_sawa.services.shioaji_market import ShioajiMarketService

DAYS = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(100)]
MOVES = [((i * 7) % 11 - 5) / 500 for i in range(100)]


def series(slope, start=100.0, moves=MOVES, days=DAYS):
    price, bars = start, []
    for day, move in zip(days, moves):
        price *= 1 + slope * move
        bars.append({"date": day, "close": price})
    return {"bars": bars}


BARS = {pb.INDEX_KEY: series(1.0, 20000), ("TW", "2330"): series(1.5), ("TW", "2412"): series(0.5), ("JP", "6857"): series(2.0),
        ("TW", "9999"): {"bars": series(1.0)["bars"][:20]}}


def read(keys):
    return {key: BARS[key] for key in keys if key in BARS}


def stock(code, value, **more):
    return {"code": code, "name": code, "productType": "stock", "direction": "Buy", "allocationValue": value, **more}


SHORT = {"code": "TMFA7", "name": "micro", "productType": "futures", "direction": "Sell", "allocationValue": 500_000, "pointValue": 10}
FUTURE = {"code": "QFFA7", "name": "mini 2330", "productType": "futures", "direction": "Buy", "allocationValue": 200_000,
          "contractSizeShares": 100, "underlyingCode": "2330"}


def portfolio(*positions, ibkr=None):
    return {"positions": list(positions), "regions": {"taiwan": {"totalAssets": 1_000_000.0}}, **({"ibkr": ibkr} if ibkr else {})}


def test_the_short_takes_exposure_away_across_both_brokers():
    ibkr = {"fetchedAt": "2026-04-01T00:00:00+00:00", "twd": {"netLiquidation": 500_000.0},
            "positions": [{"code": "6857", "name": "Advantest", "assetClass": "STK", "currency": "JPY", "marketValueTwd": 300_000.0}]}
    out = pb.summarize(portfolio(stock("2412", 400_000), FUTURE, SHORT, ibkr=ibkr), read)
    # long: 400k x 0.5 + 200k x 1.5 + 300k x 2 = 1.1m; the short is 500k of the index
    assert (out["longExposure"], out["shortExposure"], out["netExposure"]) == (1_100_000, -500_000, 600_000)
    assert (out["before"], out["after"], out["hedgedPercent"]) == (0.73, 0.4, 45.5)
    assert out["accounts"]["taiwan"]["after"] == 0.0 and out["accounts"]["ibkr"]["after"] == 1.2
    assert out["missing"] == [] and out["indexDate"] == DAYS[-1] and out["ibkrFetchedAt"].startswith("2026-04-01")


def test_a_holding_that_cannot_be_measured_is_named_not_dropped_silently():
    option = {"code": "TXO20000M6", "name": "put", "productType": "futures", "direction": "Sell", "allocationValue": 100}
    out = pb.summarize(portfolio(stock("2412", 400_000), stock("9999", 10_000), option), read)
    assert out["missing"] == ["9999", "put"] and out["hedgedPercent"] == 0.0 and out["accounts"]["ibkr"] is None


def test_nothing_is_claimed_without_index_history_or_assets():
    assert pb.summarize(portfolio(stock("2412", 1)), lambda keys: {}) is None
    assert pb.summarize({"positions": [stock("2412", 1)], "regions": {"taiwan": {"totalAssets": None}}}, read) is None
    assert pb.summarize(portfolio(), read) is None


def test_new_york_is_matched_to_the_taipei_day_after_it():
    index = {bar["date"]: bar["close"] for bar in BARS[pb.INDEX_KEY]["bars"]}
    before = [(date.fromisoformat(day) - timedelta(days=1)).isoformat() for day in DAYS]
    own = {bar["date"]: bar["close"] for bar in series(1.2, days=before)["bars"]}
    assert pb.beta(own, index, "US") == pytest.approx(1.2)
    assert pb.beta(own, index, "TW") != pytest.approx(1.2, abs=.2)


def test_an_index_future_is_worth_its_points_times_the_contract_multiplier():
    for code, points in (("TMFA7", 10), ("MXFA7", 50), ("TXFA7", 200)):
        position = SimpleNamespace(code=code, quantity=2, last_price=20000.0)
        value, shares, formula = ShioajiMarketService._futures_contract_value_details(position, contract=SimpleNamespace(underlying_kind="I"))
        assert (value, shares, formula) == (2 * 20000 * points, None, f"2 * 20000 * {points}")


def test_an_overseas_short_lowers_leverage_too():
    def merged(*values):
        ibkr = {"usdTwdRate": 32.0, "usd": {"netLiquidation": 1000.0, "grossPositionValue": 1500.0},
                "twd": {"cashBalance": 0.0, "netLiquidation": 32_000.0, "grossPositionValue": 48_000.0, "unrealizedPnl": 0.0},
                "positions": [{"quantity": 1 if value > 0 else -1, "marketValueTwd": value} for value in values]}
        return merge_ibkr_into_portfolio({"totalAssetsEstimated": 68_000.0, "totalPositionExposure": 0.0}, ibkr)["regions"]
    assert merged(48_000.0)["overseas"]["leverage"] == 1.5
    hedged = merged(40_000.0, -8_000.0)
    assert hedged["overseas"]["leverage"] == 1.0 and hedged["total"]["leverage"] == 0.32


def test_attach_uses_the_stored_prices(monkeypatch):
    from maya_sawa.services import price_fallback
    monkeypatch.setattr(price_fallback, "get_price_fallback", lambda: SimpleNamespace(read=read))
    assert pb.attach(portfolio(stock("2412", 400_000)))["beta"]["before"] == 0.2

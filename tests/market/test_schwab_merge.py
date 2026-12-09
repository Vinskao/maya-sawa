from datetime import datetime, timezone

from maya_sawa.services.schwab_account import merge_schwab_into_portfolio

NOW = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)
SNAP = {"valuedAt": "2026-12-09T13:57:00+00:00", "totalValue": 1000.0, "cash": 800.0, "source": "manual"}


def base():
    return {
        "totalAssetsEstimated": 10000.0, "cashBalance": 2000.0,
        "ibkr": {"usdTwdRate": 30.0},
        "summaryFormulas": {"totalAssetsEstimated": "TW 7,000 + IBKR 3,000"},
        "regions": {
            "taiwan": {"cash": 1000.0, "totalAssets": 7000.0},
            "overseas": {"cash": 1000.0, "totalAssets": 3000.0, "totalPnl": 5, "leverage": 1.1},
            "total": {"cash": 2000.0, "totalAssets": 10000.0, "totalPnl": 5, "leverage": 1.0},
        },
    }


def test_schwab_joins_overseas_and_total():
    p = merge_schwab_into_portfolio(base(), SNAP, NOW)
    assert p["totalAssetsEstimated"] == 40000.0
    assert p["cashBalance"] == 26000.0
    assert p["regions"]["overseas"]["totalAssets"] == 33000.0
    assert p["regions"]["overseas"]["cash"] == 25000.0
    assert p["regions"]["total"]["totalAssets"] == 40000.0
    assert p["regions"]["taiwan"]["totalAssets"] == 7000.0
    assert "Schwab 30,000" in p["summaryFormulas"]["totalAssetsEstimated"]
    assert p["schwab"]["twd"] == {"total": 30000.0, "cash": 24000.0}


def test_stale_or_missing_snapshot_or_rate_is_skipped():
    old = {**SNAP, "valuedAt": "2026-10-01T00:00:00+00:00"}
    assert merge_schwab_into_portfolio(base(), old, NOW)["totalAssetsEstimated"] == 10000.0
    assert merge_schwab_into_portfolio(base(), None, NOW)["totalAssetsEstimated"] == 10000.0
    no_rate = base(); no_rate.pop("ibkr")
    assert merge_schwab_into_portfolio(no_rate, SNAP, NOW)["totalAssetsEstimated"] == 10000.0


def test_binance_rate_is_fallback():
    p = base(); p.pop("ibkr"); p["binance"] = {"usdTwdRate": 31.0}
    assert merge_schwab_into_portfolio(p, SNAP, NOW)["totalAssetsEstimated"] == 41000.0

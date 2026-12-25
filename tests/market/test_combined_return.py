"""One total over every account, from the first day (docs/BROKER_ACCOUNTS.md)."""
from maya_sawa.services.account_series import Account, add_accounts_to_daily_rows, combined_return_history, snapshot_points

TW = [{"date": "2026-12-07", "totalAssets": 100.0}, {"date": "2026-12-08", "totalAssets": 110.0},
      {"date": "2026-12-09", "totalAssets": 110.0}, {"date": "2026-12-10", "totalAssets": 110.0}]
FX = [("2026-12-07", 10.0)]


def pct(rows):
    return [r["returnPercent"] for r in rows]


def test_taiwan_only_matches_rebased_total():
    returns, basis = combined_return_history(TW, {}, FX)
    assert pct(returns) == [0, 10, 10, 10]
    assert basis == {"accounts": ["sinopac"], "estimated": []}


def test_an_account_recorded_late_still_counts_from_the_first_day():
    # 2026-12-25: the return only showed the losses of the accounts that happened to be recorded from the first day.
    snaps = [{"valuedAt": "2026-12-09T13:57:00+00:00", "totalValue": 10.0},   # 12-09 21:57 Taipei
             {"valuedAt": "2026-12-10T05:00:00+00:00", "totalValue": 11.0}]
    returns, basis = combined_return_history(TW, {"schwab": Account("USD", snapshot_points(snaps))}, FX)
    assert pct(returns) == [0, 5, 5, 10]   # 200 -> 210 -> 210 -> 220
    assert basis == {"accounts": ["sinopac", "schwab"], "estimated": [{"account": "schwab", "before": "2026-12-09"}]}


def test_entering_the_older_value_removes_the_estimate():
    snaps = [{"valuedAt": "2026-12-01T05:00:00+00:00", "totalValue": 20.0}, {"valuedAt": "2026-12-10T05:00:00+00:00", "totalValue": 11.0}]
    returns, basis = combined_return_history(TW, {"schwab": Account("USD", snapshot_points(snaps))}, FX)
    assert pct(returns) == [0, 3.3333, 3.3333, -26.6667]   # 300 -> 310 -> 310 -> 220
    assert basis["estimated"] == []


def test_moving_money_between_two_accounts_is_not_a_return():
    cash = Account("TWD", [("2026-12-07", 50.0), ("2026-12-08", 40.0)])   # 10 went to the Taiwan account
    assert pct(combined_return_history(TW, {"cash": cash}, FX)[0]) == [0, 0, 0, 0]


def test_dollar_accounts_follow_the_exchange_rate_of_the_day():
    fx = [("2026-12-08", 10.0), ("2026-12-10", 11.0)]   # the first rate also serves the days before it
    flat = [{"date": r["date"], "totalAssets": 100.0} for r in TW]
    returns, _ = combined_return_history(flat, {"ibkr": Account("USD", [("2026-12-07", 10.0)])}, fx)
    assert pct(returns) == [0, 0, 0, 5]


def test_an_account_without_any_record_is_left_out():
    returns, basis = combined_return_history(TW, {"schwab": Account("USD", [])}, FX)
    assert pct(returns) == [0, 10, 10, 10] and basis["accounts"] == ["sinopac"]


def test_daily_rows_and_the_return_use_the_same_totals():
    series = {"ibkr": Account("USD", [("2026-12-08", 5.0)]), "cash": Account("TWD", [("2026-12-09", 40.0)])}
    rows = add_accounts_to_daily_rows(TW, series, FX)
    assert [r["totalAssets"] for r in rows] == [190, 200, 200, 200]
    assert rows[0]["ibkrAssets"] == 50 and rows[0]["cashAssets"] == 40 and rows[3]["taiwanAssets"] == 110
    assert pct(combined_return_history(TW, series, FX)[0])[-1] == round((200 / 190 - 1) * 100, 4)

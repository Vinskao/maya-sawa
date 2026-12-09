from maya_sawa.services.schwab_account import add_accounts_to_daily_rows, combined_return_history, schwab_daily_twd

TW = [{"date": "2026-12-07", "totalAssets": 100.0}, {"date": "2026-12-08", "totalAssets": 110.0},
      {"date": "2026-12-09", "totalAssets": 110.0}, {"date": "2026-12-10", "totalAssets": 110.0}]


def pct(rows):
    return [r["returnPercent"] for r in rows]


def test_taiwan_only_matches_rebased_total():
    assert pct(combined_return_history(TW, {})) == [0, 10, 10, 10]


def test_new_account_is_a_deposit_then_its_moves_count():
    snaps = [{"valuedAt": "2026-12-09T13:57:00+00:00", "totalValue": 10.0},   # 12-09 21:57 Taipei
             {"valuedAt": "2026-12-10T05:00:00+00:00", "totalValue": 11.0}]
    rows = combined_return_history(TW, {"schwab": schwab_daily_twd(snaps, 10)})
    assert pct(rows)[:3] == [0, 10, 10]
    assert rows[3]["returnPercent"] == round((1.1 * 220 / 210 - 1) * 100, 4)


def test_ibkr_present_from_day_one_counts_moves_only():
    ibkr = [("2026-12-07", 100.0), ("2026-12-08", 120.0)]
    rows = combined_return_history(TW, {"ibkr": ibkr})
    assert pct(rows) == [0, 15, 15, 15]   # 200 -> 230


def test_daily_rows_sum_all_accounts():
    rows = add_accounts_to_daily_rows(TW, {"ibkr": [("2026-12-08", 50.0)],
                                           "schwab": [("2026-12-09", 100.0)]})
    assert [r["totalAssets"] for r in rows] == [100, 160, 260, 260]
    assert rows[0]["ibkrAssets"] is None and rows[3]["schwabAssets"] == 100 and rows[3]["taiwanAssets"] == 110

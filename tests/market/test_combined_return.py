from maya_sawa.services.schwab_account import combined_return_history

TW = [{"date": "2026-12-07", "totalAssets": 100.0}, {"date": "2026-12-08", "totalAssets": 110.0},
      {"date": "2026-12-09", "totalAssets": 110.0}, {"date": "2026-12-10", "totalAssets": 110.0}]


def pct(rows):
    return [r["returnPercent"] for r in rows]


def test_taiwan_only_matches_rebased_total():
    assert pct(combined_return_history(TW, [], 30)) == [0, 10, 10, 10]


def test_schwab_first_appearance_is_a_deposit_then_its_moves_count():
    snaps = [{"valuedAt": "2026-12-09T13:57:00+00:00", "totalValue": 10.0},   # 12-09 21:57 Taipei
             {"valuedAt": "2026-12-10T05:00:00+00:00", "totalValue": 11.0}]
    rows = combined_return_history(TW, snaps, 10)
    # 12-09: +100 NT$ appears -> no change; 12-10: Schwab 100 -> 110 on a 210 base.
    assert pct(rows)[:3] == [0, 10, 10]
    assert rows[3]["returnPercent"] == round((1.1 * 220 / 210 - 1) * 100, 4)


def test_daily_rows_add_carried_forward_schwab():
    from maya_sawa.services.schwab_account import add_schwab_to_daily_rows
    rows = add_schwab_to_daily_rows(TW, [{"valuedAt": "2026-12-09T13:57:00+00:00", "totalValue": 10.0}], 10)
    assert [r["totalAssets"] for r in rows] == [100, 110, 210, 210]
    assert rows[1]["schwabAssets"] is None and rows[3]["taiwanAssets"] == 110

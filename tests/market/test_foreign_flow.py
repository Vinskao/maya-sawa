from maya_sawa.services.foreign_flow import describe
from maya_sawa.services.premarket_podcast import scripts


def day(d, foreign, trust):
    return {"date": f"2026-12-{d:02}", "foreign": foreign, "trust": trust}


HISTORY = [day(1, 100, 10), day(2, 200, 20), day(3, 300, 30), day(4, 400, 40), day(5, 500, 50)]


def test_says_more_or_less_than_yesterday_and_the_recent_average_not_just_numbers():
    reading, spoken = describe(HISTORY + [day(8, 3200, 20)])
    assert "外資買超 3,200 口" in reading
    assert "比前一日多買" in reading and "高於近五日平均" in reading      # foreign: more than before
    assert "投信買超 20 口" in reading and "比前一日少買" in reading and "低於近五日平均" in reading
    assert "兩邊同步買超" in reading
    assert "/" not in spoken and "比前一日多買" in spoken and "3,200" not in spoken


def test_flip_selling_and_split_wording():
    reading, _ = describe(HISTORY + [day(8, -900, 15)])
    assert "外資賣超 900 口" in reading and "由前一日買超轉為賣超" in reading
    assert "兩邊分歧" in reading
    reading, _ = describe([day(5, -100, -10), day(8, -300, -5)])
    assert "比前一日多賣" in reading and "比前一日少賣" in reading and "兩邊同步賣超" in reading


def test_single_day_has_no_comparison_and_empty_is_none():
    reading, _ = describe([day(8, 50, 5)])
    assert "外資買超 50 口" in reading and "比前一日" not in reading
    assert describe([]) is None
    assert describe([{"date": "2026-12-08", "foreign": None, "trust": 3}]) is None


def test_premarket_scripts_carry_the_flow_section_and_stay_valid():
    flow = describe(HISTORY + [day(8, 3200, 20)])
    reading, spoken = scripts(["道瓊 12/05 收 51,257.32，+321.99（+0.63%）"], [], "12/05", flow=flow)
    assert "台指期法人" in reading and "外資買超 3,200 口" in reading
    assert "台指期法人" in spoken and "外資買超" in spoken
    assert scripts([], [], "", flow=None) == ("", "")


YI = 100_000_000


def cash(d, foreign_yi):
    return {"date": f"2026-12-{d:02}", "foreign": foreign_yi * YI, "trust": 74 * YI, "dealer": -49 * YI}


def test_combined_puts_the_cash_market_before_the_futures():
    from datetime import date
    from maya_sawa.services.foreign_flow import combined
    reading, spoken = combined(date(2026, 12, 9), [cash(8, -412)], HISTORY + [day(8, 3200, 20)])
    assert reading.index("外資現貨") < reading.index("台指期法人")
    assert "外資現貨（12/8）大賣超 412 億元" in reading
    assert "外資現貨" in spoken and "台指期法人" in spoken


def test_combined_drops_a_side_that_is_stale_or_missing():
    from datetime import date
    from maya_sawa.services.foreign_flow import combined
    only_cash = combined(date(2026, 12, 9), [cash(8, 300)], [day(1, 5, 5)])  # futures 8 days old
    assert only_cash and "台指期法人" not in only_cash[0] and "外資現貨" in only_cash[0]
    only_futures = combined(date(2026, 12, 9), [], HISTORY + [day(8, 3200, 20)])
    assert only_futures and "外資現貨" not in only_futures[0]
    assert combined(date(2026, 12, 20), [cash(8, 300)], [day(8, 1, 1)]) is None
    assert combined(date(2026, 12, 9), [], []) is None


# The real week of 2026-11-30: foreign cash and TXF trading, with the TXF net open interest.
WEEK_CASH = [(30, 343, "11"), (1, 18, "12"), (2, -3, "12"), (3, 344, "12"), (4, -412, "12")]
WEEK_FUT = [(-2454, -109983), (-568, -110584), (2503, -108075), (493, -106688), (3116, -103586)]


def _week():
    dates = [f"2026-{m}-{d:02}" for d, _, m in WEEK_CASH]
    cash_points = [{"date": day_, "foreign": v * YI, "trust": 74 * YI, "dealer": 0} for day_, (_, v, _m) in zip(dates, WEEK_CASH)]
    futures = [{"date": day_, "foreign": t, "trust": 0, "oi": oi} for day_, (t, oi) in zip(dates, WEEK_FUT)]
    return cash_points, futures


def test_reads_cash_against_futures_and_says_short_covering_is_not_turning_long():
    from maya_sawa.services.foreign_flow import cross
    reading, spoken = cross(*_week())
    assert reading.splitlines()[0] == "外資現貨×期貨（12/4）：現貨賣超、台指期買超，方向相反。"
    assert "期貨仍是淨空單 103,586 口，比前一日減少 2.9%：今天的買盤是回補空單，還不是翻多。" in reading
    assert "近 5 日累計：現貨買超、台指期買超，方向相同。" in reading
    assert "103,586" not in spoken and "回補空單" in spoken


def test_no_cross_reading_when_the_two_sides_are_not_the_same_day():
    from maya_sawa.services.foreign_flow import cross
    cash_points, futures = _week()
    assert cross(cash_points, futures[:-1]) is None
    assert cross([], futures) is None


def test_combined_carries_the_cross_reading():
    from datetime import date
    from maya_sawa.services.foreign_flow import combined
    reading, _ = combined(date(2026, 12, 7), *_week())
    assert reading.index("台指期法人") < reading.index("外資現貨×期貨")

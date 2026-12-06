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

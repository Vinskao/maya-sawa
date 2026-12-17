from datetime import date

from maya_sawa.services import market_macro as macro

HTML = """<div>2026年11月台灣製造業採購經理人指數(PMI) (2026年12 月1日發布)</div>
<p>新增訂單與生產動能放緩。具領先指標意義的<b>新增訂單指數</b>回跌6.6個百分點至56.6%，創最大單月跌幅。</p>
<p>交通工具產業新增訂單指數驟跌20.3個百分點至35.0%。</p>"""


def test_cier_new_orders_takes_the_manufacturing_figure_and_the_month_before():
    rows = macro.parse_cier_new_orders(HTML)
    assert [(r["code"], r["period"], r["value"]) for r in rows] == [
        ("TW_PMI_NEW_ORDERS", "2026-10", "63.2"), ("TW_PMI_NEW_ORDERS", "2026-11", "56.6")]


def test_a_rise_and_january_are_handled():
    rows = macro.parse_cier_new_orders("2027年1月台灣製造業採購經理人指數 新增訂單指數回升2.0個百分點至52.0%")
    assert [(r["period"], r["value"]) for r in rows] == [("2026-12", "50.0"), ("2027-01", "52.0")]


def test_unreadable_text_gives_nothing_instead_of_a_guess():
    assert macro.parse_cier_new_orders("2026年12月台灣製造業採購經理人指數 訂單轉弱") == []


def test_us_gdp_is_collected_with_history_back_to_the_margin_debt_start():
    assert macro.FRED_SERIES["GDP"][2] == "quarterly"
    assert macro.fred_observation_start("GDP", "quarterly", date(2026, 12, 18)) == "1997-01-01"
    assert "GDP" in macro.FULL_HISTORY_CODES and "TW_PMI_NEW_ORDERS" in macro.PMI_SERIES

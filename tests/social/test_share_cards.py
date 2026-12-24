"""Data cards: every table that says something on its own can be shared and posted (docs/SHARE_CARDS.md, owner's request of 2026-12-25)."""
import io
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.share_card_db import ShareCardDatabase
from maya_sawa.services import share_cards as cards
from maya_sawa.services.share_card_sources import coverage, refresh
from maya_sawa.services.social import card_promo, service_promo
from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.post_text import LIMITS, build_post
from maya_sawa.services.social.runner import image_urls, run_once

TAIPEI = ZoneInfo("Asia/Taipei")
FRIDAY = date(2026, 12, 25)
EVENING = datetime(2026, 12, 25, 18, 10, tzinfo=TAIPEI)


def engine():
    return create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


def history(spikes=(), last=FRIDAY, days=200):
    """Quiet weekdays up to `last`; `spikes`: {day: shares}."""
    found, day = [], last
    while len(found) < days:
        if day.weekday() < 5:
            found.append([day.isoformat(), dict(spikes).get(day, 1000 + day.day)])
        day -= timedelta(days=1)
    return found[::-1]


def series(code, values, start="2026-12-24", step=1):
    last = date.fromisoformat(start)
    rows = [{"period": (last - timedelta(days=step * (len(values) - 1 - n))).isoformat(), "value": str(value)} for n, value in enumerate(values)]
    return {"code": code, "value": rows[-1]["value"], "referencePeriod": rows[-1]["period"], "history": rows}


def months(code, last, values):
    year, month = map(int, last.split("-"))
    rows = []
    for back, value in enumerate(reversed(values)):
        index = year * 12 + month - 1 - back
        rows.append({"period": f"{index // 12}-{index % 12 + 1:02d}", "value": str(value)})
    return {"code": code, "value": rows[0]["value"], "referencePeriod": last, "history": rows[::-1]}


MACRO = {item["code"]: item for item in [
    months("CUUR0000SA0", "2026-11", [100 + n * .3 for n in range(24)]), months("CUUR0000SA0L1E", "2026-11", [200 + n * .4 for n in range(24)]),
    months("LNS14000000", "2026-11", [4 + n / 100 for n in range(24)]), months("CES0000000001", "2026-11", [159000 + n for n in range(24)]),
    months("TW_EXPORTS", "2026-09", [100 + n * 5 for n in range(24)]), months("XTEXVA01KRM667S", "2026-10", [100 + n * 6 for n in range(24)]),
    *[{**months(code, "2026-09", values), "history": [{"period": f"{2025 + n // 4}-{(n % 4) * 3 + 3:02d}", "value": str(v)} for n, v in enumerate(values)]}
      for code, values in {"CSP_CAPEX": [100, 110, 120, 130, 140, 181, 230.42], "CSP_OPERATING_CASH_FLOW": [150, 150, 160, 170, 180, 186, 198.6],
                           "CSP_CAPEX_OCF_RATIO": [67, 73, 75, 76, 78, 97.4, 116.0], "NVDA_GUARANTEE_EXPOSURE": [0.86, 108.5], "NVDA_NON_MARKETABLE_EQUITY": [47.9, 61.65],
                           "CRWV_DEBT": [35.55, 47.51], "CRWV_DEBT_DUE_12M": [6.18, 10.97], "CRWV_CASH": [5.52, 4.12], "CRWV_RPO": [103.7, 132.3]}.items()],
    series("DFEDTARL", [4.25] * 100 + [4.0] * 300), series("DFEDTARU", [4.5] * 100 + [4.25] * 300), series("POLICY_RATE_TW", [2.0] * 400),
    series("ECBDFR", [2.5] * 399 + [2.75]), series("POLICY_RATE_JP", [1.0] * 390 + [1.25] * 10), series("POLICY_RATE_KR", [3.25] * 400),
    series("TW_VIX", [20] * 60 + [37.89]), series("US_VIX", [15.5] * 61), series("BAMLH0A0HYM2", [3.7] * 60 + [3.58]),
    series("TW_MARGIN_MAINTENANCE", [160] * 60 + [154.46]), series("TW_MARGIN_BALANCE", [4300] * 60 + [4203.95]), series("DFII10", [2.8] * 60 + [2.86]),
]}
AVERAGES = {"20": {"distancePct": -2.29}, "60": {"distancePct": -10.8}, "240": {"distancePct": -6.11}}
DATA = {
    "macro": MACRO,
    "volumes": [("4576", "大銀微系統", history({date(2026, 12, 21): 9000, date(2026, 12, 24): 7000})), ("5388", "中磊", history({date(2026, 12, 23): 9000})),
                ("6285", "啟碁", history({date(2026, 12, 22): 9000})), ("2330", "台積電", history({date(2026, 11, 3): 9000}, days=200)), ("9999", "新上市", history(days=30))],
    "tw_watch": [{"symbol": f"10{n}", "name": f"強{n}", "lastStrong": "2026-12-24", "pct": 5 + n / 2, "turnover": 6e8} for n in range(12)]
                + [{"symbol": "2000", "name": "上週", "lastStrong": "2026-12-18", "pct": 9.9, "turnover": 6e8}],
    "us_watch": [{"symbol": f"US{n}", "name": f"Company {n}", "pinned": False, "reasons": [
        {"kind": "strong", "detail": f"單日強勢 +{6 + n}.5%", "at": "2026-12-23T11:00:00-05:00"}, {"kind": "strong", "detail": "單日強勢 +88.0%", "at": "2026-12-21T04:00:00-05:00"}]} for n in range(4)]
                + [{"symbol": "EARN", "name": "Earnings", "reasons": [{"kind": "earnings", "detail": "財報 12/9", "at": "2026-12-23T11:00:00-05:00"}]}],
    "institutional": [{"date": f"2026-12-{day}", "foreign": day * 10 ** 9, "trust": -(10 ** 8), "dealer": 0, "total": day * 10 ** 9 - 10 ** 8} for day in (17, 18, 21, 22, 23, 24, 25)],
    "trend": {"levels": {"date": "2026-12-24", "close": 38040.02}, "counts": {"bear": 4, "bull": 2}, "verdictCount": 4,
              "signals": [{"key": key, "name": key, "side": side, "detail": "收盤 38,040", "detailEn": "Close 38,040"} for key, side in
                          (("annual", "bear"), ("averages", "bear"), ("volume", "bear"), ("foreignCash", "bull"), ("foreignFutures", "bear"), ("margin", "bull"))],
              "markets": [{"code": code, "name": name, "nameEn": code, "date": "2026-12-24", "close": 38040.02, "averages": AVERAGES, "live": False}
                          for code, name in (("TW_TAIEX", "台股加權"), ("US_NASDAQ", "那斯達克"), ("US_SOX", "費城半導體"), ("JP_NIKKEI", "日經 225"))]},
    "macro_nodes": [{"code": code, "updatedAt": "2026-12-22T01:00:00+00:00", "content": f"【判讀】{view} 高收益利差 3.57%（12/21，12/18 為 3.65%）、投資級 0.96%；利差收斂。\n資料截點：x"}
                    for code, view in (("CREDIT-SPREADS", "中性"), ("REAL-YIELD", "逆風"), ("YIELD-CURVE", "逆風"), ("TW-TRADE", "順風"), ("FOCUS-FX", "中性"))],
    "market_sizes": [{"id": f"m{n}", "name": {"zh": f"市場{n}", "en": f"Market {n}"}, "latest": {
        "year": 2025, "value": 16.5, "currency": "USD", "unit": "billion", "forecastYear": 2030, "forecastValue": 26.0, "sourceName": "TrendForce"}} for n in range(4)],
    "sectors": [{"id": f"s{n}", "name": f"類股{n}", "us": [{"symbol": "MU", "name": "Micron"}], "tw": [{"code": "2408", "name": "南亞科"}]} for n in range(6)],
    "revenues": [{"code": f"30{n}", "name": f"公司{n}", "period": "2026-11", "yoyPercent": 10.0 * n, "revenue": 635968.0} for n in range(12)]
                + [{"code": "4000", "name": "還沒公布", "period": "2026-10", "yoyPercent": 900.0, "revenue": 1.0}],
    "conferences": [{"code": "4576", "name": "大銀微系統", "heldOn": date(2026, 12, 11), "keyPoints": "・第三季營收 12.18 億元。\n・毛利率 42.4%。\n・矽光子平台出貨增加。\n・第四點。"},
                    {"code": "2330", "name": "台積電", "heldOn": date(2026, 8, 1), "keyPoints": "・舊的。\n・舊的。\n・舊的。"}],
    "insiders": [{"code": f"23{n}", "name": f"內部{n}", "month": "2026-11", "net": 60000 * (n + 1), "increased": n + 1, "compared": 9, "uniform": False} for n in range(4)]
                + [{"code": "2400", "name": "配股", "month": "2026-11", "net": 9 ** 9, "increased": 9, "compared": 9, "uniform": True}],
    "claims": [{"published_at": "2026-12-22T00:00:00+00:00", "segment": segment, "direction": direction, "report_id": f"r{n}"}
               for n, (segment, direction) in enumerate([("foundry", "tailwind")] * 5 + [("foundry", "headwind")] * 2 + [("memory", "tailwind")] * 3 + [("csp", "neutral")] * 2 + [("optical", "headwind")])],
}
BUILT = {kind.id: kind.build(DATA, EVENING) for kind in cards.KINDS}


def words(value):
    if isinstance(value, dict):
        return [text for item in value.values() for text in words(item)]
    if isinstance(value, list):
        return [text for item in value for text in words(item)]
    return [value] if isinstance(value, str) else []


@pytest.mark.parametrize("kind", cards.KINDS, ids=lambda kind: kind.id)
def test_every_kind_makes_a_complete_card_in_both_languages(kind):
    card = BUILT[kind.id]
    assert card and card["kind"] == kind.id and re.fullmatch(cards.ISSUE, card["issue"])
    date.fromisoformat(card["asOf"])
    assert len(card["rows"]) >= 3 and all(len(row) == len(card["columns"]) for row in card["rows"])
    for part in ("title", "lead", "note", "source"):
        assert card[part]["zh"] and card[part]["en"] and not re.search("[一-鿿]", card[part]["en"]), part
    assert all(column["en"] or column.get("zhOnly") for column in card["columns"])
    assert re.search(r"\d{4}", card["dated"]["zh"]) and card["dated"]["en"]
    assert card["researcher"] in {"maya", "chin", "uiobbeci"}


@pytest.mark.parametrize("kind", cards.KINDS, ids=lambda kind: kind.id)
def test_a_post_says_enough_on_its_own_and_fits_every_network(kind):
    entry = card_promo.entry_of(BUILT[kind.id], 1, EVENING)
    text = build_post(service_promo.as_source(entry), "threads")
    assert len(text) <= LIMITS["threads"]
    assert f"https://tymultiverse.cc/tools/cards/{kind.id}/{BUILT[kind.id]['issue']}?utm_source=threads&utm_campaign={kind.id}" in text
    assert text.count("\n") >= 5 and text.endswith("非投資建議。")
    assert not re.search("她|(?<!其)他|持股名單|庫存|買進|賣出訊號|保證", entry["text"])
    # The day of the post is not the day of the data: "last night U.S. stocks rose" would be wrong on most evenings.
    assert not re.search("昨晚|昨天|今天|今晚|明天", entry["text"])


@pytest.mark.parametrize("kind", cards.KINDS, ids=lambda kind: kind.id)
@pytest.mark.parametrize("shape,size", card_promo.SIZES.items())
def test_the_picture_keeps_everything_inside(kind, shape, size):
    image = Image.open(io.BytesIO(card_promo.render(BUILT[kind.id], shape))).convert("RGB")
    assert image.size == size
    for box in ((0, 0, size[0], 40), (0, size[1] - 40, size[0], size[1]), (0, 0, 40, size[1]), (size[0] - 40, 0, *size)):
        assert image.crop(box).getcolors() == [((box[2] - box[0]) * (box[3] - box[1]), card_promo.BG)]


def test_volume_week_ranks_the_days_of_the_week_of_the_data():
    card = BUILT["volume-week"]
    assert (card["issue"], [row[0]["zh"] for row in card["rows"]]) == ("2026-12-25", ["大銀微系統 4576", "中磊 5388", "啟碁 6285"])
    assert card["rows"][0][1] == {"zh": "週一第 1、週四第 2", "en": "Mon #1, Thu #2"}
    saturday = cards.volume_week({**DATA, "volumes": DATA["volumes"][:3]}, EVENING + timedelta(days=1))
    assert saturday["issue"] == "2026-12-25" and len(saturday["rows"]) == 3


def test_volume_week_waits_until_nearly_all_stocks_have_the_day():
    late = [(code, name, rows[:-1]) for code, name, rows in DATA["volumes"][:3]]
    card = cards.volume_week({"volumes": DATA["volumes"][:1] + late[1:]}, EVENING)
    assert card is None


def test_the_volume_list_comes_from_the_public_groups_and_never_from_holdings():
    groups = [{"members": [{"market": "TW", "code": "3081", "name": "聯亞"}, {"market": "US", "code": "LITE", "name": "Lumentum"}]}]
    sectors = [{"tw": [{"code": "3081", "name": "聯亞"}, {"code": "2408", "name": "南亞科"}]}]
    assert coverage(groups, sectors, [{"symbol": "2059", "name": "川湖"}]) == {"3081": "聯亞", "2408": "南亞科", "2059": "川湖"}
    from maya_sawa.services import share_card_sources
    import inspect
    assert not re.search("latest_auto|custom_symbols|traded_since|positions|portfolio", inspect.getsource(share_card_sources))


def test_only_moves_of_this_week_count_and_a_premarket_echo_of_friday_does_not():
    assert [row[0]["zh"] for row in BUILT["strong-us"]["rows"]] == ["Company 3 US3", "Company 2 US2", "Company 1 US1", "Company 0 US0"]
    assert BUILT["strong-us"]["rows"][0][1] == {"zh": "+9.5%", "en": "+9.5%", "tone": "up"}
    assert "上週 2000" not in words(BUILT["strong-tw"]["rows"]) and BUILT["strong-tw"]["rows"][0][0]["zh"] == "強11 1011"


def test_a_rate_change_makes_a_new_issue_and_no_change_does_not():
    card = BUILT["policy-rates"]
    assert card["issue"] == "2026-12-24"   # the euro area moved on the last day
    rows = {row[0]["en"]: [cell["zh"] for cell in row[1:]] for row in card["rows"]}
    assert rows["United States"][0] == "4.00–4.25%" and rows["Euro area"][:2] == ["2.75%", "2.50%"]
    assert rows["Taiwan"][2] == "一年多沒變"
    later = {**DATA, "macro": {**MACRO, **{code: {**item, "history": item["history"] + [{"period": "2026-12-28", "value": item["history"][-1]["value"]}]}
                                         for code, item in MACRO.items() if code.startswith(("DFEDTAR", "POLICY", "ECB"))}}}
    assert cards.policy_rates(later, EVENING)["issue"] == "2026-12-24"


def test_exports_wait_until_both_countries_have_the_month():
    """From 2026-11-30 the server could not read the customs file, although October was out: "not published yet" was wrong.
    A month that is missing here says nothing about whether it was published."""
    card = BUILT["exports"]
    assert card["issue"] == "2026-09" and card["dated"]["zh"] == "資料到 2026-09" and len(card["rows"]) == 6
    assert "尚未公布" not in words(card) and all(re.match(r"[+-]?\d", cell["zh"]) for row in card["rows"] for cell in row[1:])


def test_revenue_is_only_ranked_within_one_month_that_most_have_reported():
    assert "還沒公布 4000" not in words(BUILT["revenue"]["rows"]) and BUILT["revenue"]["issue"] == "2026-11"
    few = {"revenues": [{**row, "period": "2026-12"} if n < 2 else row for n, row in enumerate(DATA["revenues"][:12])]}
    assert cards.revenue(few, EVENING) is None


def test_an_empty_month_is_left_out_and_a_figure_names_its_own_quarter():
    gap = {**MACRO["CUUR0000SA0"], "history": [{**row, "value": "-"} if row["period"] == "2026-10" else row for row in MACRO["CUUR0000SA0"]["history"]]}
    card = cards.us_economy({"macro": {**MACRO, "CUUR0000SA0": gap}}, EVENING)
    assert [row[1]["zh"] for row in card["rows"]][1] == "—" and not any("2026-10" in line for line in card["post"]["lines"])
    guarantee = {**MACRO["NVDA_GUARANTEE_EXPOSURE"], "history": [{"period": "2025-12", "value": "0.86"}, {"period": "2026-09", "value": "108.5"}]}
    row = cards.ai_financing({"macro": {**MACRO, "NVDA_GUARANTEE_EXPOSURE": guarantee}}, EVENING)["rows"][0]
    assert [cell["zh"] for cell in row[1:]] == ["1,085 億（2026-07）", "8.6 億（2025-10）"]


def test_a_number_is_never_broken_over_two_lines():
    for width in range(12, 30):
        lines = card_promo.wrap("淨空單 99,484 口（5 日前 -101,935）", width, len)
        assert any("99,484" in line for line in lines) and any("-101,935" in line for line in lines)
        assert not any(line.endswith("（") or line.startswith("）") for line in lines) and max(map(len, lines)) <= width + 1


def test_figures_with_a_month_use_the_height_instead_of_small_type():
    """Two long figures side by side forced 28 points and left a third of the picture empty; the month goes below its figure."""
    measure = lambda text, points, weight="Bold": sum(1 if ord(c) > 0x2e80 else .56 for c in text) * points
    long = [("CoreWeave 已簽約未認列", "1,323 億（2026-09）", "1,037 億（2026-06）")] * 6
    card = {**BUILT["ai-financing"], "rows": [[{"zh": text, "en": text} for text in row] for row in long]}
    plain = card_promo._table(card, 952, 840, range(46, 21, -2), measure)
    points, widths, rows, gap = card_promo.table_for_post(card, 952, 840, range(46, 21, -2), measure)
    assert plain[0] < 34 <= points and len(rows) == 6
    assert rows[0] == [["CoreWeave 已簽約未認列"], ["1,323 億", "2026-09"], ["1,037 億", "2026-06"]]
    assert sum(widths) + gap * (len(widths) - 1) <= 952
    for kind in ("exports", "policy-rates", "volume-week"):   # nothing to gain there: as before
        assert card_promo.table_for_post(BUILT[kind], 952, 840, range(46, 21, -2), measure) == card_promo._table(BUILT[kind], 952, 840, range(46, 21, -2), measure)


def test_a_monthly_card_is_dated_by_its_month_not_by_the_day_it_was_made():
    assert [BUILT[kind]["dated"]["zh"] for kind in ("us-economy", "cloud-capex", "market-sizes")] == ["資料到 2026-11", "資料到 2026 Q3", "整理於 2026-12-25"]


def test_old_conferences_and_share_grants_are_left_out():
    assert BUILT["conference"]["issue"] == "4576-2026-12-11" and len(BUILT["conference"]["rows"]) == 4
    assert "配股 2400" not in words(BUILT["insiders"]["rows"])


def test_reports_are_counted_and_never_quoted():
    assert [[cell["zh"] for cell in row] for row in BUILT["report-topics"]["rows"]][0] == ["晶圓代工", "5", "0", "2"]
    assert "claim" not in json.dumps(BUILT["report-topics"])


@pytest.mark.parametrize("kind", cards.KINDS, ids=lambda kind: kind.id)
def test_no_data_means_no_card(kind):
    empty = {name: type(value)() for name, value in DATA.items()}
    assert kind.build(empty, EVENING) is None


# ---- issues are kept as they were ----

def test_an_issue_never_changes_after_it_was_made():
    db = ShareCardDatabase(engine())
    card = BUILT["volume-week"]
    assert db.save(card, EVENING) is True
    assert db.save({**card, "rows": []}, EVENING + timedelta(hours=3)) is False
    assert db.read("volume-week", card["issue"])["rows"] == card["rows"]
    assert db.read("volume-week", "latest")["issue"] == card["issue"]
    assert db.read("volume-week", "2020-01-01") is None and db.read("nothing", "latest") is None


def test_an_issue_made_with_a_wrong_rule_disappears_and_can_be_made_again():
    store = engine()
    before, after = ShareCardDatabase(store), ShareCardDatabase(store, {"exports": 2})
    wrong, right = {**BUILT["exports"], "issue": "2026-10", "revision": 1}, {**BUILT["exports"], "revision": 2}
    assert before.save(wrong, EVENING) and before.issues("exports") == ["2026-10"]
    assert after.read("exports", "2026-10") is None and after.read("exports", "latest") is None and after.issues("exports") == [] and after.latest() == []
    assert after.save(right, EVENING + timedelta(hours=1)) is True
    assert after.save({**wrong, "revision": 2, "lead": right["title"]}, EVENING + timedelta(days=9)) is True   # the same name, made properly this time
    assert after.issues("exports") == ["2026-10", "2026-09"] and after.read("exports", "2026-10")["lead"] == right["title"]
    assert after.save(wrong, EVENING + timedelta(days=10)) is False and BUILT["exports"]["revision"] == cards.BY_ID["exports"].revision


def test_better_words_for_a_post_reach_an_issue_that_exists_but_its_table_stays():
    db = ShareCardDatabase(engine())
    card = BUILT["sector-pairs"]
    db.save({**card, "post": {**card["post"], "hook": "舊的開頭"}}, EVENING)
    assert db.save(card, EVENING + timedelta(hours=3)) is False
    found = db.read("sector-pairs", card["issue"])
    assert found["post"] == card["post"] and found["rows"] == card["rows"] and datetime.fromisoformat(found["createdAt"]) == EVENING
    # Another table under the same name: the words belong to that one, so nothing is touched.
    assert db.save({**card, "rows": card["rows"][:3], "post": {**card["post"], "hook": "別的表"}}, EVENING) is False
    assert db.read("sector-pairs", card["issue"])["post"] == card["post"]


def test_refresh_keeps_going_when_one_source_is_down_and_does_not_store_an_unfinished_day():
    db = ShareCardDatabase(engine())

    class Sources(dict):
        def __missing__(self, name):
            if name == "trend":
                raise RuntimeError("down")
            return DATA[name]
    made = refresh(db, Sources(), EVENING)
    assert "volume-week" in made and "market-levels" not in made
    assert refresh(db, Sources(), EVENING) == []
    morning = ShareCardDatabase(engine())
    assert "volume-week" not in refresh(morning, Sources(), EVENING.replace(hour=11))   # today is still trading
    assert "cloud-capex" in {row["kind"] for row in morning.latest()}


# ---- posting ----

def made(kind, issue, created):
    return {**BUILT[kind], "issue": issue, "createdAt": created.isoformat()}


def test_each_day_has_its_own_card_and_an_issue_goes_out_once():
    saturday = EVENING + timedelta(days=1)
    issues = [made("volume-week", "2026-12-25", saturday), made("institutional-week", "2026-12-25", EVENING), made("cloud-capex", "2026-09", EVENING)]
    first = card_promo.pick(issues, [], EVENING)
    assert (first["code"], first["round"], first["series"]) == ("cards.institutional-week", 1, "card")
    assert card_promo.pick(issues, [first], EVENING + timedelta(hours=1)) is None
    second = card_promo.pick(issues, [first], saturday)
    assert second["code"] == "cards.volume-week"
    tuesday = card_promo.pick(issues, [first, second], EVENING + timedelta(days=4))
    assert tuesday["code"] == "cards.cloud-capex"
    assert card_promo.pick(issues, [first, second, tuesday], EVENING + timedelta(days=11)) is None
    assert card_promo.pick(issues, [], EVENING.replace(hour=9)) is None


def test_an_old_weekly_table_is_not_posted_as_news():
    issues = [made("institutional-week", "2026-12-11", EVENING - timedelta(days=14))]
    assert card_promo.pick(issues, [], EVENING) is None


@pytest.fixture
def outbox():
    return SocialOutbox(engine())


def test_nothing_is_posted_before_the_owner_said_yes(outbox, monkeypatch):
    issues = [made("institutional-week", "2026-12-25", EVENING)]
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "true")
    monkeypatch.delenv("SHARE_CARD_PROMOTION_ENABLED", raising=False)
    assert service_promo.sources(outbox, EVENING, fetch=lambda: [], visits=lambda: {}, cards=lambda: issues) == []
    view = service_promo.summary(outbox, [], {}, EVENING, issues)
    assert view["cards"]["enabled"] is False and view["cards"]["next"]["title"] == "資料卡：三大法人這週買了還是賣了"
    assert [row["kind"] for row in view["cards"]["kinds"]] == [kind.id for kind in cards.KINDS]


def test_a_card_is_sent_once_with_its_own_picture_and_page(outbox, monkeypatch):
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "true")
    monkeypatch.setenv("SHARE_CARD_PROMOTION_ENABLED", "true")
    issues, posted = [made("institutional-week", "2026-12-25", EVENING)], []
    for hours in (0, 1):
        now = EVENING + timedelta(hours=hours)
        run_once(outbox, sources=lambda since: service_promo.sources(outbox, now, fetch=lambda: [], visits=lambda: {}, cards=lambda: issues),
                 current=lambda kind, code: service_promo.current(outbox, code), now=now, notify=lambda *a: None,
                 publishers={"threads": lambda source: posted.append(source) or {"id": "1", "url": "u"}})
    assert [source["id"] for source in posted] == ["service:cards.institutional-week:1"]
    assert image_urls(posted[0]) == ["https://tymultiverse.cc/maya-sawa/market/publishing/share-cards/institutional-week/2026-12-25/post.png"]


# ---- the public addresses ----

def test_cards_are_public_and_unknown_ones_are_not_found(monkeypatch):
    from maya_sawa.api import share_cards as api
    db = ShareCardDatabase(engine())
    db.save(BUILT["volume-week"], EVENING)
    monkeypatch.setattr(api, "database", lambda: db)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    listed = client.get("/market/share-cards").json()["kinds"]
    assert [(row["kind"], row["issues"], row["more"]) for row in listed] == [("volume-week", ["2026-12-25"], "/stocks/")]
    body = client.get("/market/share-cards/volume-week/latest").json()
    assert body["issue"] == "2026-12-25" and "post" not in body
    assert client.get("/market/publishing/share-cards/volume-week/2026-12-25/preview.png").headers["content-type"] == "image/png"
    for path in ("share-cards/volume-week/2020-01-01", "share-cards/nope/latest", "publishing/share-cards/volume-week/2026-12-25/huge.png"):
        assert client.get(f"/market/{path}").status_code == 404

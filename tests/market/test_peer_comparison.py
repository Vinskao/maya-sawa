"""2026-12-23: holders of one stock want to see how it differs from its peers; the table is fixed, the text is written by a routine."""
import asyncio
import copy
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from maya_sawa.api import market
from maya_sawa.databases.market_ai_analysis_db import MarketAiAnalysisDatabase
from maya_sawa.databases.market_industry_db import MarketIndustryDatabase
from maya_sawa.services import peer_comparison as peers

GROUP = {"id": "pqc-security", "name": {"zh": "後量子資安", "en": "Post-quantum security"}, "diagram": None,
         "members": [{"recordCode": "3529", "name": "力旺", "market": "TW", "role": "PUF 矽智財"},
                     {"recordCode": "LSCC-US", "name": "Lattice", "market": "US", "role": "控制與安全 FPGA"}]}
TODAY = date(2026, 12, 23)
both = lambda text: {"zh": text, "en": text}
SUMMARY = "三家都賣防量子破解的產品，收錢的時間卻不同。Lattice 賣晶片，出貨就有營收；力旺賣設計授權，要等客戶的晶片量產才收得到錢，所以題材再熱，財報也不會同時反映。"


def comparison():
    codes = ["3529", "LSCC-US", "5274"]   # 5274 is a peer outside the group
    return {"asOf": "2026-12-23", "companies": [{"recordCode": code, "name": code} for code in codes], "summary": both(SUMMARY),
            "rows": {row: {code: {**both("說明"), "basis": "fact"} for code in codes} for row in peers.TEXT_ROWS},
            "differences": [{"title": both("架構"), "body": both("一家可重寫電路，一家賣授權。")}] * 2,
            "sources": [{"title": "10-K", "url": "https://www.sec.gov/a", "date": "2026-02-01"}, {"title": "年報", "url": "https://mops.twse.com.tw/b", "date": "2026-04-01"}]}


def check(data):
    return peers.validate_comparison(json.dumps(data, ensure_ascii=False), GROUP["members"], TODAY)


def test_a_complete_comparison_is_accepted():
    assert check(comparison())["asOf"] == "2026-12-23"


@pytest.mark.parametrize("change, message", [
    (lambda d: d["companies"].pop(0), "missing group members 3529"),
    (lambda d: d["rows"].pop("moat"), "rows must be exactly"),
    (lambda d: d["rows"]["risk"].pop("5274"), "one cell for every company"),
    (lambda d: d["rows"]["risk"]["3529"].update(basis="sure"), "basis"),
    (lambda d: d["rows"]["risk"]["3529"].update(zh="長" * 91), "longer than 90"),
    (lambda d: d["summary"].update(en=" "), "summary.en is empty"),
    (lambda d: d.update(sources=[]), "sources"),
    (lambda d: d["sources"][0].update(url="javascript:alert(1)"), "https url"),
    (lambda d: d.update(asOf="2027-01-05"), "future"),
    (lambda d: d["differences"].pop(), "2 to 5"),
])
def test_the_first_problem_is_named_so_the_routine_can_fix_it(change, message):
    data = copy.deepcopy(comparison())
    change(data)
    with pytest.raises(ValueError, match=message):
        check(data)


def test_the_words_of_the_instructions_are_not_a_conclusion():
    """2026-12-25: 11 of the 13 published comparisons had the title 「領先者的弱點與落後者的優勢」, copied from the routine's own prompt."""
    data = comparison()
    data["differences"] = [{"title": both("領先者的弱點與落後者的優勢"), "body": both("台達電規模最大，但出貨晚。")},
                           {"title": both("看起來像但其實不同：展示不等於出貨"), "body": both("都有展示，只有一家出貨。")}]
    with pytest.raises(ValueError) as refused:
        check(data)
    assert "differences[0].title" in str(refused.value) and "differences[1].title" in str(refused.value)      # both named at once
    data["differences"] = [{"title": both("台達電最大，但要等下一代機櫃才放量"), "body": both("領先者的弱點是時程。")}] * 2
    assert check(data)


def test_a_reader_is_not_told_how_the_search_went():
    """Real cells: 「本次搜尋未找到具體光連接技術說明」, 「站內數字顯示兩家毛利率都超過 83%」."""
    data = comparison()
    data["rows"]["technology"]["3529"].update(zh="本次搜尋未找到具體光連接技術說明。", basis="unknown")
    data["differences"][0] = {"title": both("毛利率一樣高"), "body": both("站內數字顯示兩家毛利率都超過 83%。")}
    with pytest.raises(ValueError) as refused:
        check(data)
    message = str(refused.value)
    assert "rows.technology.3529" in message and "公開資料沒有說明" in message and "differences[0].body" in message and "站內" in message
    data = comparison()
    data["rows"]["technology"]["3529"].update(zh="公開資料沒有說明產品規格。", basis="unknown")
    assert check(data)


def test_the_summary_is_a_post_of_its_own_so_one_short_line_is_not_enough():
    data = comparison()
    data["summary"]["zh"] = "三家賣的東西不同。"
    with pytest.raises(ValueError, match="summary.zh"):
        check(data)


def test_every_text_problem_comes_back_in_one_answer():
    """The routine may resend three times; one problem per answer was not enough for the daily reading."""
    data = comparison()
    data["summary"]["en"] = " "
    data["rows"]["risk"]["3529"].update(zh="長" * 91)
    data["rows"]["moat"]["5274"].update(basis="sure")
    data["differences"][1] = {"title": both("長" * 41), "body": both("一家賣晶片。")}
    with pytest.raises(ValueError) as refused:
        check(data)
    assert len(str(refused.value).split("\n")) == 4


def test_figures_come_from_stored_prices_and_filings():
    bars = [{"date": f"d{i:03d}", "close": 100 + i} for i in range(130)]
    assert peers.price_figures(bars) == {"change1m": 9.6, "change6m": 110.1, "fromHigh": 0.0, "priceDate": "d129"}
    assert peers.price_figures([]) == {}
    assert peers.price_figures(bars[:5])["change1m"] is None   # too short is empty, never zero
    assert peers.taiwan_figures({"monthly": [{"period": "2026-11", "yoyPercent": 58.56}], "quarterly": [{"period": "2026Q3", "grossMargin": 40.1, "operatingMargin": 12.2}]}) == {
        "revenueYoY": 58.6, "revenuePeriod": "2026-11", "grossMargin": 40.1, "operatingMargin": 12.2, "marginPeriod": "2026Q3"}
    quarters = [{"end": "2025-09-27", "revenue": 100}, {"end": "2026-06-30", "revenue": 120}, {"end": "2026-09-30", "revenue": 150, "grossProfit": 90, "operatingIncome": 30}]
    assert peers.overseas_figures(quarters) == {"revenueYoY": 50.0, "grossMargin": 60.0, "operatingMargin": 20.0, "revenuePeriod": "2026-09-30", "marginPeriod": "2026-09-30"}
    assert peers.overseas_figures([]) == {}


@pytest.fixture
def service(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'peers.db'}")
    industries, analyses = MarketIndustryDatabase(engine), MarketAiAnalysisDatabase(engine)
    industries.save_group(GROUP)

    async def taiwan(code):
        return {"monthly": [{"period": "2026-11", "yoyPercent": 10.0}], "quarterly": []}

    async def overseas(code, market):
        raise RuntimeError("not collected")
    prices = lambda items: {key: {"bars": [{"date": "2026-12-22", "close": 5.0}]} for key in items}
    return peers.PeerComparison(industries, analyses, prices, taiwan, overseas)


def save(service, data, revision=0):
    from maya_sawa.databases.market_ai_analysis_db import MarketAiAnalysis, MarketAiAnalysisRevision
    now = datetime.now(timezone.utc)
    common = dict(product_type="peer", code="PQC-SECURITY", revision=revision + 1, model="m", content=json.dumps(data), updated_by="a", updated_at=now)
    with service.analyses.sessions.begin() as session:
        session.merge(MarketAiAnalysis(**common, created_at=now))
        session.merge(MarketAiAnalysisRevision(**common))


def test_the_table_is_useful_before_the_ai_has_written_and_one_missing_source_only_empties_its_cells(service):
    found = asyncio.run(service.group("pqc-security"))
    assert found["analysis"] is None and [c["recordCode"] for c in found["companies"]] == ["3529", "LSCC-US"]
    assert found["companies"][0]["figures"]["revenueYoY"] == 10.0
    assert found["companies"][1]["figures"] == {"change1m": None, "change6m": None, "fromHigh": 0.0, "priceDate": "2026-12-22"}
    assert asyncio.run(service.group("nothing")) is None


def test_the_written_rows_and_added_peers_join_the_same_table(service):
    save(service, comparison())
    found = asyncio.run(service.group("pqc-security"))
    assert [(c["recordCode"], c["member"]) for c in found["companies"]] == [("3529", True), ("LSCC-US", True), ("5274", False)]
    assert found["revision"] == 1 and found["analysis"]["summary"]["zh"] == SUMMARY


def test_new_old_and_changed_groups_are_due_first(service):
    service.industries.save_group({**GROUP, "id": "aaa-new"})
    save(service, comparison())
    now = datetime.now(timezone.utc)
    assert [(g["id"], g["due"]) for g in service.overview(now)] == [("aaa-new", True), ("pqc-security", False)]
    assert all(g["due"] for g in service.overview(now + timedelta(days=8)))
    service.industries.save_group(GROUP)   # saved again: its members may have changed
    assert {g["id"]: g["due"] for g in service.overview(now)}["pqc-security"] is True


def test_the_agent_may_save_a_checked_comparison_and_other_types_keep_their_limit(service, monkeypatch):
    saved = []
    monkeypatch.setattr(market, "market_industry_db", service.industries)
    monkeypatch.setattr(market.market_ai_analysis_db, "save", lambda *args: saved.append(args) or {"revision": 1})
    app = FastAPI()
    app.include_router(market.router)
    app.dependency_overrides[market.analysis_editor] = lambda: market.AGENT_EDITOR
    client = TestClient(app)
    put = lambda url, content: client.put(f"/market/dashboard/analysis/{url}", json={"model": "m", "content": content, "expectedRevision": 0})
    good = json.dumps({**comparison(), "asOf": date.today().isoformat()}, ensure_ascii=False)
    assert put("pqc-security?productType=peer", good).status_code == 200
    assert saved[0][:2] == ("peer", "PQC-SECURITY")
    assert put("pqc-security?productType=peer", "{}").status_code == 422
    assert put("nothing?productType=peer", good).status_code == 404
    assert put("2330?productType=stock", "字" * 20001).status_code == 422


def test_taiwan_companies_carry_their_official_english_name(service):
    """2026-12-23: the writer called 6213 (ITEQ) "EMC", which is another listed company."""
    service.english = lambda: {"3529": "eMemory", "9999": "OTHER"}
    assert [c.get("nameEn") for c in asyncio.run(service.group("pqc-security"))["companies"]] == ["eMemory", None]

    def down():
        raise RuntimeError("offline")
    service.english = down
    assert len(asyncio.run(service.group("pqc-security"))["companies"]) == 2   # the table never depends on it


def test_english_names_read_both_exchanges_and_survive_an_outage():
    from maya_sawa.services.english_names import DAY, EnglishNames
    now, asked, broken = [0.0], [], set()

    def fetch(url):
        asked.append(url)
        if any(part in url for part in broken):
            raise OSError("down")
        return [{"公司代號": "6213", "英文簡稱": "ITEQ"}] if "twse" in url else [{"SecuritiesCompanyCode": "3324", "Symbol": " AURAS "}, {"SecuritiesCompanyCode": "1", "Symbol": ""}]
    names = EnglishNames(fetch, lambda: now[0])
    assert names() == {"6213": "ITEQ", "3324": "AURAS"} and names() and len(asked) == 3
    now[0] = DAY + 1
    broken.add("twse")
    assert names()["6213"] == "ITEQ" and len(asked) == 6
    now[0] += 601
    broken.clear()
    assert names() and len(asked) == 9


def test_foreign_companies_get_english_names_from_the_quote_source():
    from maya_sawa.services.english_names import OverseasNames, short_name
    assert [short_name(n) for n in ("Kohoku Kogyo CO.,LTD.", "SEIKOH GIKEN Co., Ltd.", "SK hynix Inc.", "Lumentum")] == ["Kohoku Kogyo", "SEIKOH GIKEN", "SK hynix", "Lumentum"]
    now, asked = [0.0], []

    def fetch(symbol):
        asked.append(symbol)
        if symbol == "1.KQ":
            return "Second Board Corp."
        if symbol != "6524.T":
            raise OSError("not found")
        return "Kohoku Kogyo CO.,LTD."
    names = OverseasNames(fetch, lambda: now[0])
    assert names(["6524-JP", "9-JP", "1-KR"]) == {"6524-JP": "Kohoku Kogyo", "1-KR": "Second Board"}
    assert names(["6524-JP", "9-JP"]) and asked == ["6524.T", "9.T", "1.KS", "1.KQ"]   # kept; a miss waits ten minutes
    now[0] = 601
    names(["9-JP"])
    assert asked[-1] == "9.T" and len(asked) == 5


def test_the_first_reader_after_a_restart_waits_for_the_slowest_source_only():
    # 2026-12-25: right after a release the sources were asked one after the other for 23 seconds. The site gives up after 20,
    # so the English pages showed Chinese company names.
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from maya_sawa.services.english_names import EnglishNames, OverseasNames
    files, companies, asked = threading.Barrier(3, timeout=2), threading.Barrier(2, timeout=2), []

    def file(url):
        asked.append(url)
        files.wait()                                       # passes only while all three are being asked
        return [{"公司代號": "1", "英文簡稱": "ONE"}]

    def company(symbol):
        companies.wait()
        return {"1.T": "First Corp.", "2.T": "Second Corp."}[symbol]
    names = EnglishNames(file)
    with ThreadPoolExecutor(2) as readers:                 # two readers at the same time share one download
        assert list(readers.map(lambda _: names(), range(2))) == [{"1": "ONE"}] * 2
    assert len(asked) == 3
    assert OverseasNames(company)(["1-JP", "2-JP"]) == {"1-JP": "First", "2-JP": "Second"}


def test_the_group_asks_only_for_companies_without_an_english_name(service):
    asked = []
    service.english = lambda: {}
    service.industries.group = lambda _: {"id": "x", "name": {"zh": "光", "en": "Optics"}, "members": [
        {"recordCode": "6524-JP", "name": "湖北工業", "role": ""}, {"recordCode": "LITE-US", "name": "Lumentum", "role": ""}]}
    service.overseas_english = lambda codes: asked.append(codes) or {"6524-JP": "Kohoku Kogyo"}
    assert [c.get("nameEn") for c in asyncio.run(service.group("x"))["companies"]] == ["Kohoku Kogyo", None] and asked == [["6524-JP"]]

    def down(codes):
        raise RuntimeError("offline")
    service.overseas_english = down
    assert len(asyncio.run(service.group("x"))["companies"]) == 2


def test_the_sites_english_layer_gets_names_by_their_chinese_name():
    from maya_sawa.services.english_names import EnglishNames
    answers = {"twse": [{"公司代號": "2301", "公司簡稱": "光寶科", "英文簡稱": "LTC"}],
               "O": [{"SecuritiesCompanyCode": "3105", "CompanyAbbreviation": "穩懋", "Symbol": "WIN\u3000"},
                     {"SecuritiesCompanyCode": "6000", "CompanyAbbreviation": "ABC", "Symbol": "ABC"}],
               "R": [{"SecuritiesCompanyCode": "7000", "CompanyAbbreviation": "光寶科", "Symbol": "OTHER"}, {"SecuritiesCompanyCode": "7001"}]}
    names = EnglishNames(fetch=lambda url: answers["twse" if "twse" in url else url[-1]], clock=lambda: 1.0)
    assert names.by_chinese_name() == {"光寶科": "LTC", "穩懋": "WIN"} and names()["2301"] == "LTC"

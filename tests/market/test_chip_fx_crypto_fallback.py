"""Second sources for chips, crypto and exchange rates (docs/DATA_SOURCES.md). Figures are real ones for 2026-12-21,
checked against the exchange's own tables that day."""
import asyncio
import json
from datetime import date

import httpx

from maya_sawa.services import chip_fallback as cf

DAY = date(2026, 12, 21)


def flow(name, buy, sell):
    return {"name": name, "buy": buy, "sell": sell, "date": "2026-12-21"}


def test_institutional_matches_each_exchange_definition_of_foreign():
    rows = [flow("Foreign_Investor", 20843500, 14454754), flow("Foreign_Dealer_Self", 10, 0), flow("Investment_Trust", 586025, 2660),
            flow("Dealer_self", 1142500, 56000), flow("Dealer_Hedging", 902610, 16739)]
    listed = cf.chip_values("twse:institutional", rows)
    assert listed == {"foreign_net_shares": 6388746, "investment_trust_net_shares": 583365, "dealer_net_shares": 1972371,
                      "all_institutions_net_shares": 8944492}
    assert cf.chip_values("tpex:institutional", rows)["foreign_net_shares"] == 6388756   # OTC counts foreign dealers in


def test_margin_and_borrow_use_the_same_field_names_as_the_exchange_parsers():
    margin = [{"MarginPurchaseBuy": 659, "MarginPurchaseCashRepayment": 8, "MarginPurchaseLimit": 6483091, "MarginPurchaseSell": 1202,
               "MarginPurchaseTodayBalance": 27413, "MarginPurchaseYesterdayBalance": 27964, "ShortSaleBuy": 4, "ShortSaleCashRepayment": 0,
               "ShortSaleLimit": 6483091, "ShortSaleSell": 12, "ShortSaleTodayBalance": 26, "ShortSaleYesterdayBalance": 18}]
    values = cf.chip_values("twse:margin-balance", margin)
    assert (values["margin_buy_lots"], values["margin_balance_lots"], values["short_balance_lots"]) == (659, 27413, 26)
    assert cf.chip_values("tpex:margin-balance", margin)["margin_previous_balance_lots"] == 27964
    borrow = [{"MarginShortSalesCurrentDayBalance": 26000, "SBLShortSalesShortSales": 62000, "SBLShortSalesReturns": 47000,
               "SBLShortSalesAdjustments": 0, "SBLShortSalesCurrentDayBalance": 12678514}]
    assert cf.chip_values("twse:borrow-short", borrow) == {"short_balance_shares": 26000, "borrow_short_sell_shares": 62000,
        "borrow_short_return_shares": 47000, "borrow_short_adjustment_shares": 0, "borrow_short_balance_shares": 12678514}


def test_fetch_keeps_only_that_day_and_stops_when_the_quota_is_spent():
    asked = []

    def get(url, params):
        asked.append(params["data_id"])
        if params["data_id"] == "2317":
            raise RuntimeError("402")
        return {"data": [flow("Investment_Trust", 5, 1)]}

    assert cf.chip_rows("twse:institutional", DAY, ["2330", "2317", "2454"], get) == [{"code": "2330", "name": "2330",
        "values": {"foreign_net_shares": 0, "investment_trust_net_shares": 4, "dealer_net_shares": 0, "all_institutions_net_shares": 4}}]
    assert asked == ["2330", "2317"]
    assert cf.chip_rows("twse:foreign-holding", DAY, ["2330"], get) == []


def test_market_totals():
    rows = [flow("Foreign_Investor", 318068699920, 267510033720), flow("Foreign_Dealer_Self", 0, 0), flow("Investment_Trust", 61611221442, 57431181878),
            flow("Dealer_self", 11152260781, 3644685864), flow("Dealer_Hedging", 4086389526, 1811991632), flow("total", 394918571669, 330397893094)]
    assert cf.institutional_total(DAY, lambda *a: {"data": rows}) == {"date": "2026-12-21", "foreign": 50558666200, "trust": 4180039564,
                                                                      "dealer": 9781972811, "total": 64520678575}
    margin = [{"name": "MarginPurchaseMoney", "date": "2026-12-21", "TodayBalance": 424005710000}]
    assert cf.margin_balance_yi(DAY, lambda *a: {"data": margin}) == 4240.0571
    assert cf.institutional_total(DAY, lambda *a: {"data": []}) is None


def test_collector_writes_finmind_rows_only_for_codes_that_board_already_had(monkeypatch):
    from maya_sawa.services import market_history_collector as module
    writes = []
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(module.urllib.error.URLError("down")))
    monkeypatch.setattr(module.market_history_db, "write_source_day", lambda *a, **k: writes.append((a, k)))
    monkeypatch.setattr(module.market_history_db, "codes_with_data", lambda source, codes: {"2330"})
    monkeypatch.setattr(module, "chip_rows", lambda source, day, codes: [{"code": c, "name": c, "values": {"foreign_net_shares": 1}} for c in codes])
    monkeypatch.setattr(module, "is_recent", lambda day: True)
    module.MarketHistoryCollector()._collect_source_day("twse:institutional", DAY, ["2330", "3105"])
    args, kwargs = writes[-1]
    assert [row["code"] for row in args[3]] == ["2330"] and kwargs["status"] == "error"
    assert kwargs["source_url"].startswith("https://api.finmindtrade.com/")


def test_twse_total_falls_back_after_both_tries():
    from maya_sawa.services import institutional_total as it
    stored = []

    class Db:
        def days(self, a, b): return set()
        def upsert(self, row): stored.append(row)

    async def run():
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
        return await it.collect(client, Db(), DAY, days=0, gap=0, retry_wait=0, backup=lambda day: {"date": day.isoformat()})

    assert asyncio.run(run()) == 1 and stored == [{"date": "2026-12-21"}]


def test_crypto_uses_coinbase_when_binance_fails_without_overwriting_binance_days(monkeypatch):
    from maya_sawa.services.binance_market import BinanceMarketCollector
    from tests.integrations.test_binance_market import KLINES, fake_fetch, memory_db

    async def coinbase(path, params):
        if path.endswith("/candles"):   # [time, low, high, open, close, volume], newest first
            return [[1793232000, 80000, 81000, 80500, 80900, 6.3], [1793145600, 1, 2, 1, 2, 1.0]]
        return {"open": "80200", "high": "81000", "low": "80000", "last": "80900", "volume": "41.5"}

    monkeypatch.setenv("BINANCE_SYMBOLS", "BTC")
    db = memory_db()
    asyncio.run(BinanceMarketCollector(db=db, fetch=fake_fetch([])).collect_once())
    down = BinanceMarketCollector(db=db, fetch=fake_fetch([], error=RuntimeError("down")), backup=coinbase)
    down.quote_seconds = down.history_seconds = 0
    asyncio.run(down.collect_once())
    result = down.read("BTC")
    quote = result["datasets"]["quote"]["payload"]
    assert (quote["close"], quote["source"], quote["volume"]) == (80900.0, "Coinbase", None)
    assert [bar["close"] for bar in result["daily"]] == [80909.77, 80724.72, 80900]
    assert dashboard(result)["quoteSource"] == "Coinbase"


def dashboard(result):
    from maya_sawa.services.binance_market import dashboard_quote
    return dashboard_quote("BTC", result["datasets"]["quote"])


def test_exchange_rates_fall_back_to_yahoo(monkeypatch):
    from maya_sawa.services.ibkr_market import IbkrMarketService
    monkeypatch.delenv("USD_TWD_RATE", raising=False)
    prices = {"TWD": 33.135, "JPY": 161.653, "KRW": 1337.51, "HKD": 7.8356, "EUR": 0.9356}

    def handler(request):
        if "yahoo" not in request.url.host:
            return httpx.Response(503)
        code = request.url.path.rsplit("/", 1)[-1].split("=")[0]
        return httpx.Response(200, json={"chart": {"result": [{"meta": {"regularMarketPrice": prices[code]}}]}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await IbkrMarketService._fetch_fx(IbkrMarketService.__new__(IbkrMarketService), client)

    rates, source = asyncio.run(run())
    assert source == "yahoo" and rates["USD"] == 33.135 and round(rates["JPY"], 4) == 0.205

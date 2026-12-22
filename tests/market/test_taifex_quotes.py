import asyncio
import json
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import httpx

from maya_sawa.services import taifex_quotes, twse_quotes
from maya_sawa.services.shioaji_market import ShioajiMarketService

TAIPEI = ZoneInfo("Asia/Taipei")
at = lambda day, hour, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=TAIPEI)


def row(symbol, last, reference, time="012657", **extra):
    return {"SymbolID": symbol, "DispCName": "名稱", "CDate": "20261222", "CTime": time, "CLastPrice": last,
            "CRefPrice": reference, "COpenPrice": "1", "CHighPrice": "3", "CLowPrice": "1", "CTotalVolume": "29636", **extra}


def client(calls):
    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        rows = ([row("TXF-P", "", "38667.49", ""), row("TXFB7-M", "38300.00", "38990.00"), row("TXFA7-M", "38214.00", "38926.00")]
                if request.url.path.endswith("getQuoteList") else
                [row("TMFA7-M", "38208.00", "38926.00", "233000"), row("RSFA7-M", "", "4035.00", "", SpotID="3529"),
                 row("TMFA7-F", "38941.00", "39892.00", "134500"), row("RSFA7-F", "4035.00", "3810.00", "134452", SpotID="3529"),
                 row("UIFA7-M", "", "931.00", ""), {"SymbolID": ""}])
        return httpx.Response(200, json={"RtCode": "0", "RtData": {"QuoteList": rows}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_night_session_front_month_and_held_contracts():
    calls = []
    held = [{"productType": "futures", "code": code} for code in ("TMFA7", "RSFA7", "UIFA7", "TXF")] + [{"productType": "stock", "code": "2330"}]
    quotes = {q["symbol"]: q for q in taifex_quotes.fetch_futures_quotes(held, at(23, 1, 27), client=client(calls))}
    assert set(quotes) == {"TXFA7", "TMFA7", "RSFA7"}  # UIFA7 has no price at all: keep the stored one
    assert calls[0]["MarketType"] == "1"
    assert calls[1] == {"SymbolID": ["RSFA7-M", "RSFA7-F", "TMFA7-M", "TMFA7-F", "UIFA7-M", "UIFA7-F"]}
    assert (quotes["RSFA7"]["close"], quotes["RSFA7"]["timestamp"]) == (4035.0, "2026-12-22T13:44:52+08:00")  # day close
    front = quotes["TXFA7"]
    assert (front["snapshotKey"], front["deliveryMonth"], front["close"], front["change"], front["changePercent"]) == \
        ("TXF", "202701", 38214.0, -712.0, -1.83)
    assert front["timestamp"] == "2026-12-23T01:26:57+08:00"  # the row still carries the 12/22 trading date
    assert quotes["TMFA7"]["timestamp"] == "2026-12-22T23:30:00+08:00" and "snapshotKey" not in quotes["TMFA7"]


def test_stock_futures_keep_their_underlying():
    quote = taifex_quotes._quote(row("RSFA7-F", "4035.00", "3810.00", "134452", SpotID="3529"), at(22, 14))
    assert quote["underlyingCode"] == "3529" and quote["timestamp"] == "2026-12-22T13:44:52+08:00"


def test_sessions():
    times = [at(22, 8, 44), at(22, 8, 45), at(22, 14, 0), at(22, 14, 30), at(22, 15), at(23, 5, 15), at(23, 6),
             at(26, 3), at(26, 15), at(27, 10), at(28, 3)]  # Sat 03:00 is Friday's night; Mon 03:00 is closed
    assert [taifex_quotes.session(t) for t in times] == [None, "0", "0", None, "1", "1", None, "1", None, None, None]


def test_source_failure_returns_nothing():
    broken = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert taifex_quotes.fetch_futures_quotes([], at(22, 10), client=broken) == []


def test_refresh_stores_futures_at_night_when_the_stock_market_is_closed(monkeypatch):
    from maya_sawa.databases.market_fundamentals_db import market_fundamentals_db
    monkeypatch.delenv("SHIOAJI_QUOTE_POLL_ENABLED", raising=False)
    monkeypatch.setattr(market_fundamentals_db, "quote_storage_ready", True)
    store = Mock()
    monkeypatch.setattr(market_fundamentals_db, "save_quote_snapshots", store)
    monkeypatch.setattr(twse_quotes, "collecting", lambda now: False)
    monkeypatch.setattr(twse_quotes, "fetch_taiwan_quotes", stocks := Mock())
    monkeypatch.setattr(taifex_quotes, "session", lambda now: "1")
    quote = {"productType": "futures", "symbol": "TXFA7", "snapshotKey": "TXF", "close": 38214}
    monkeypatch.setattr(taifex_quotes, "fetch_futures_quotes", lambda selected, now: [quote])
    service = ShioajiMarketService()
    service._last_quote_attempt = float("-inf")
    written = {}
    service._write_cached_payload = lambda key, value, ttl: written.update({key: value})
    asyncio.run(service._refresh_quote_batch([]))
    stocks.assert_not_called()
    store.assert_called_once_with([quote])
    assert written["TXF"]["symbol"] == "TXFA7"

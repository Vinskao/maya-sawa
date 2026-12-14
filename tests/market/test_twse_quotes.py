import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

from maya_sawa.services import twse_quotes
from maya_sawa.services.shioaji_market import ShioajiMarketService

TAIPEI = ZoneInfo("Asia/Taipei")


def row(code, z, y, **extra):
    return {"c": code, "n": "名稱", "d": "20261214", "t": "12:32:10", "z": z, "y": y, "o": "1", "h": "3", "l": "1",
            "v": "18683", **extra}


class Client:
    requests = []

    def get(self, url, params):
        self.requests.append(params["ex_ch"])
        body = {"rtcode": "0000", "msgArray": [
            row("t00", "37108.00", "36814.39", v=None), row("2330", "-", "2010.0000", b="2045.0000_2040.0000_"),
            row("3081", "1440.0000", "1525.0000"), row("9999", "-", "10.0", b="-"), {"c": "", "z": "-"}]}
        return Mock(status_code=200, content=json.dumps(body).encode(), raise_for_status=lambda: None)


def test_taiwan_stocks_and_the_index_in_one_request():
    client = Client()
    rows = twse_quotes.fetch_taiwan_quotes(
        [{"productType": "stock", "code": "2330"}, {"productType": "stock", "code": "3081"},
         {"productType": "stock", "code": "9999"}, {"productType": "futures", "code": "TXFL6"}], client=client)
    by_code = {item["symbol"]: item for item in rows}
    assert set(by_code) == {"2330", "3081", "TAIEX"} and len(client.requests) == 1
    assert client.requests[0].split("|")[:3] == ["tse_t00.tw", "tse_2330.tw", "otc_2330.tw"]
    # no trade in the last five seconds ("-"): the best bid stands in
    assert (by_code["2330"]["close"], by_code["2330"]["change"], by_code["2330"]["changePercent"]) == (2045.0, 35.0, 1.74)
    assert by_code["2330"]["volumeShares"] == 18_683_000 and by_code["TAIEX"]["productType"] == "index"
    assert by_code["3081"]["timestamp"] == "2026-12-14T12:32:10+08:00"
    assert by_code["3081"]["source"] == "TWSE MIS" and by_code["3081"]["fetchedAt"]


def test_collects_only_around_the_taiwan_session():
    at = lambda day, hour, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=TAIPEI)
    assert [twse_quotes.collecting(t) for t in (at(14, 8, 59), at(14, 9), at(14, 14), at(14, 14, 1), at(13, 10))] \
        == [False, True, True, False, False]


def test_refresh_stores_twse_quotes_every_ten_minutes_without_the_broker(monkeypatch):
    from maya_sawa.databases.market_fundamentals_db import market_fundamentals_db

    monkeypatch.delenv("SHIOAJI_QUOTE_POLL_ENABLED", raising=False)
    monkeypatch.setattr(market_fundamentals_db, "quote_storage_ready", True)
    store = Mock()
    monkeypatch.setattr(market_fundamentals_db, "save_quote_snapshots", store)
    monkeypatch.setattr(twse_quotes, "collecting", lambda now: True)
    row = {"productType": "stock", "symbol": "2330", "close": 1414}
    fetch = Mock(return_value=[row])
    monkeypatch.setattr(twse_quotes, "fetch_taiwan_quotes", fetch)
    clock = [1000.0]
    monkeypatch.setattr("maya_sawa.services.shioaji_market.time.monotonic", lambda: clock[0])
    service = ShioajiMarketService()
    service._run_with_relogin = AsyncMock()
    service._write_cached_payload = Mock()
    for seconds in (0, 599, 600):
        clock[0] = 1000.0 + seconds
        asyncio.run(service._refresh_quote_batch([{"productType": "stock", "code": "2330"}]))
    assert fetch.call_count == 2 and store.call_count == 2
    service._run_with_relogin.assert_not_called()

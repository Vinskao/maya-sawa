"""Daily futures prices come from the exchange's open data for programs: two requests a run, never its website."""
import asyncio
import io
import json
import urllib.error
from datetime import date, datetime, timedelta, timezone

import pytest

from maya_sawa.services import market_history_collector as module

TW = timezone(timedelta(hours=8))
FUTURES = [{"code": "TXF", "name": "TAIEX Futures"}, {"code": "QFFA7", "name": "小型台積電期貨", "deliveryMonth": ""},
           {"code": "PWFL6", "name": "a December contract", "deliveryMonth": ""}]


def price(contract, month, last, session="一般", settlement="38287"):
    return {"Date": "20261224", "Contract": contract, "ContractMonth(Week)": month, "Open": "1", "High": "3", "Low": "1", "Last": last,
            "Change": "942", "%": "2.52%", "Volume": "46609", "SettlementPrice": settlement, "OpenInterest": "119912", "TradingSession": session}


def holder(product, who, net):
    return {"Date": "20261224", "ContractCode": product, "Item": who, "TradingVolume(Long)": "5", "TradingVolume(Short)": "2",
            "TradingVolume(Net)": "3", "OpenInterest(Long)": "10", "OpenInterest(Short)": "20", "OpenInterest(Net)": net}


PRICES = [price("TX", "202612", "9"), price("TX", "202701", "38306"), price("TX", "202701", "38162", "盤後", "NULL"),
          price("QFF", "202701", "2945", settlement="NULL"), price("QFFA", "202701", "1")]
HOLDERS = [holder("臺股期貨", "自營商", "-2671"), holder("臺股期貨", "投信", "98617"), holder("臺股期貨", "外資及陸資", "-99484"),
           holder("小型臺指期貨", "外資及陸資", "1")]


@pytest.fixture
def world(monkeypatch):
    class World:
        writes, asked, answer, runs = [], [], None, {}

        def write_source_day(self, source, day, product, rows, codes, **more):
            self.writes.append((source, day, {row["code"]: row["values"] for row in rows}, sorted(codes), more["status"]))

    one = World()
    one.sessions, one.writes, one.asked, one.runs = True, [], [], {}

    def urlopen(request, timeout):
        one.asked.append(request.full_url)
        if one.answer:
            raise one.answer
        return io.BytesIO(json.dumps(PRICES if "DailyMarketReportFut" in request.full_url else HOLDERS).encode("utf-8-sig"))

    monkeypatch.setattr(module, "market_history_db", one)
    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(module, "futures_runs", lambda: one.runs.get("futures-history", (None, None)))
    monkeypatch.setattr(module, "note", lambda schedule, ok=True, at=None: one.runs.update({schedule: (at, None) if ok else (None, at)}))
    return one


def test_two_requests_bring_every_contract(world):
    module.MarketHistoryCollector().collect_futures_codes(FUTURES)
    assert len(world.asked) == 2 and all(url.startswith("https://openapi.taifex.com.tw/") for url in world.asked)
    prices, positions = world.writes[0], next(one for one in world.writes if one[0] == "taifex:futures-institutional" and "TXF" in one[3])
    assert prices[:2] == ("taifex:daily-futures-price", date(2026, 12, 24))
    # On 24 December the front month is January; A is January and L is December. The night session is not the day's bar.
    assert prices[2]["TXF"]["close"] == 38306 and prices[2]["TXF"]["settlement"] == 38287
    assert prices[2]["QFFA7"] == {"open": 1, "high": 3, "low": 1, "close": 2945, "change": 942, "volume_contracts": 46609,
                                  "open_interest_contracts": 119912}
    assert "PWFL6" not in prices[2] and "PWFL6" in prices[3]                    # expired: no price that day
    assert positions[2]["TXF"]["foreign_net_open_interest"] == -99484 and positions[2]["TXF"]["trust_net_open_interest"] == 98617
    assert any(one[3] == ["PWFL6", "QFFA7"] and one[4] == "no_data" for one in world.writes)  # published for all stock futures together


def test_a_refusal_ends_the_run_at_once_and_is_written_down(world):
    world.answer = urllib.error.HTTPError("https://x", 403, "Forbidden", {}, None)
    now = datetime(2026, 12, 25, 18, 31, tzinfo=TW)
    collector = module.MarketHistoryCollector()
    collector.run_futures(FUTURES, now)
    assert len(world.asked) == 1 and not world.writes and world.runs["futures-history"] == (None, now)
    collector.run_futures(FUTURES, now + timedelta(hours=5))                    # a contract just added must wait too
    assert len(world.asked) == 1
    world.answer = None
    collector.run_futures(FUTURES, now + timedelta(hours=6))
    assert len(world.asked) == 3 and world.writes


def test_a_deploy_does_not_download_again(world):
    due = module.futures_due
    ran = datetime(2026, 12, 24, 18, 31, tzinfo=TW)
    world.runs["futures-history"] = (ran, None)
    assert not due(ran + timedelta(minutes=5)) and not due(ran + timedelta(hours=13))
    assert due(datetime(2026, 12, 25, 8, 1, tzinfo=TW)) and due(datetime(2026, 12, 25, 18, 31, tzinfo=TW))
    world.runs["futures-history"] = (ran, ran + timedelta(hours=14))            # refused at 08:31
    assert not due(ran + timedelta(hours=19)) and due(ran + timedelta(hours=20))
    world.runs.clear()
    assert due(ran)


def test_the_loop_asks_only_when_due(world, monkeypatch):
    ran = []
    collector = module.MarketHistoryCollector()
    monkeypatch.setattr(module.market_dashboard_db, "latest_futures_selections", lambda: FUTURES)
    monkeypatch.setattr(collector, "run_futures", lambda items, now: ran.append(len(items)) or True)
    told = []

    async def beat(schedule, ok=True):
        told.append((schedule, ok))
    monkeypatch.setattr(module, "beat", beat)
    answers = iter([True, False])
    monkeypatch.setattr(module, "futures_due", lambda now: next(answers))
    naps = []

    async def sleep(seconds):
        naps.append(seconds)
        if len(naps) == 2:
            raise asyncio.CancelledError
    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(collector._daily_futures_loop())
    assert ran == [3] and told == [("futures-history", True)] and min(naps) >= 300


def test_adding_a_contract_does_not_count_as_the_daily_run(world):
    now = datetime(2026, 12, 25, 12, 0, tzinfo=TW)
    assert module.MarketHistoryCollector().run_futures(FUTURES[1:2], now)
    assert world.writes and "futures-history" not in world.runs


def test_an_answer_that_is_not_data_is_a_failure(world, monkeypatch):
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda request, timeout: io.BytesIO(b"<html>maintenance</html>"))
    now = datetime(2026, 12, 25, 18, 31, tzinfo=TW)
    module.MarketHistoryCollector().run_futures(FUTURES, now)
    assert not world.writes and world.runs["futures-history"] == (None, now)

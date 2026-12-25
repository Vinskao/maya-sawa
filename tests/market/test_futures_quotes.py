"""Futures quotes come from the owner's broker account: TXF and the held contracts, every 15 minutes while they trade."""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from maya_sawa.services import futures_session, shioaji_market, twse_quotes
from maya_sawa.services.shioaji_market import ShioajiMarketService

at = lambda day, hour, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=ZoneInfo("Asia/Taipei"))
FUTURE = {"productType": "futures", "symbol": "TXFA7", "snapshotKey": "TXF", "close": 38214}
STOCK = {"productType": "stock", "symbol": "2330", "close": 1414}
SELECTED = [{"productType": "stock", "code": "2330"}, {"productType": "futures", "code": "QFFA7"}]


def test_sessions():
    times = [at(22, 8, 44), at(22, 8, 45), at(22, 14, 0), at(22, 14, 30), at(22, 15), at(23, 5, 15), at(23, 6),
             at(26, 3), at(26, 15), at(27, 10), at(28, 3)]  # Sat 03:00 is Friday's night; Mon 03:00 is closed
    assert [futures_session.session(t) for t in times] == [None, "0", "0", None, "1", "1", None, "1", None, None, None]


def test_contract_months():
    assert futures_session.delivery_month("QFFA7", at(24, 9)) == "202701"
    assert futures_session.delivery_month("TXF", at(24, 9)) is None


@pytest.fixture
def world(monkeypatch):
    from maya_sawa.databases.market_fundamentals_db import market_fundamentals_db
    monkeypatch.delenv("SHIOAJI_QUOTE_POLL_ENABLED", raising=False)
    monkeypatch.setattr(shioaji_market, "resolve_shioaji_credentials", lambda: ("key", "secret"))
    monkeypatch.setattr(market_fundamentals_db, "quote_storage_ready", True)
    it = SimpleNamespace(clock=0.0, stocks_open=True, session="0", stored=[], cached={}, twse=Mock(return_value=[STOCK]))
    monkeypatch.setattr(market_fundamentals_db, "save_quote_snapshots", lambda rows: it.stored.append([row["symbol"] for row in rows]))
    monkeypatch.setattr(twse_quotes, "collecting", lambda now: it.stocks_open)
    monkeypatch.setattr(twse_quotes, "fetch_taiwan_quotes", it.twse)
    monkeypatch.setattr(futures_session, "session", lambda now: it.session)
    monkeypatch.setattr(shioaji_market.time, "monotonic", lambda: 100000 + it.clock)
    it.service = ShioajiMarketService()
    it.broker = it.service._run_with_relogin = AsyncMock(return_value=[FUTURE])
    it.service._write_cached_payload = lambda key, value, ttl: it.cached.update({key: value})

    def refresh(seconds):
        it.clock = seconds
        return asyncio.run(it.service._refresh_quote_batch(SELECTED))
    it.refresh = refresh
    return it


def test_the_broker_is_asked_every_fifteen_minutes_and_stocks_every_ten(world):
    for seconds in range(0, 1801, 60):
        world.refresh(seconds)
    assert world.broker.await_count == 3 and world.twse.call_count == 4        # 0, 15, 30 and 0, 10, 20, 30 minutes
    assert world.stored == [["2330", "TXFA7"], ["2330"], ["TXFA7"], ["2330"], ["2330", "TXFA7"]]


def test_the_shared_cache_keeps_both_kinds_between_their_turns(world):
    world.refresh(0)
    world.refresh(600)
    assert {row["symbol"] for row in world.cached["DASHBOARD_QUOTES_V3"]} == {"2330", "TXFA7"}
    assert world.cached["TXF"]["symbol"] == "TXFA7"
    world.stocks_open = False                                                   # night: yesterday's cash prices are not "live"
    world.refresh(5000)
    assert {row["symbol"] for row in world.cached["DASHBOARD_QUOTES_V3"]} == {"TXFA7"}


def test_a_broker_failure_keeps_the_stock_prices_and_waits_for_the_next_turn(world):
    world.broker.side_effect = RuntimeError("allowance used up")
    assert [row["symbol"] for row in world.refresh(0)] == ["2330"]
    world.refresh(60)
    assert world.broker.await_count == 1


def test_nothing_is_asked_while_futures_are_closed(world):
    world.session = None
    world.refresh(0)
    world.broker.assert_not_awaited()


def test_only_the_front_month_and_held_contracts_are_quoted(monkeypatch):
    txf, held = SimpleNamespace(code="TXFA7", underlying_kind="I"), SimpleNamespace(code="QFFA7", underlying_kind="S", underlying_code="2330")
    snapshots = Mock(side_effect=lambda contracts: [SimpleNamespace(close=100, open=100, high=100, low=100, total_volume=1, ts=None) for _ in contracts])
    api = SimpleNamespace(Contracts=SimpleNamespace(Stocks={"2330": SimpleNamespace(code="2330")}, Futures=[[txf, held]]), snapshots=snapshots)
    monkeypatch.setattr(ShioajiMarketService, "_nearest_txf_contract", lambda api: txf)
    monkeypatch.setattr(ShioajiMarketService, "_mini_tsmc_contract", lambda api: 1 / 0)
    rows = ShioajiMarketService._fetch_futures_quotes(api, SELECTED)
    snapshots.assert_called_once()
    assert {row["symbol"]: row.get("snapshotKey") for row in rows} == {"QFFA7": None, "TXFA7": "TXF"}
    assert next(row for row in rows if row["symbol"] == "QFFA7")["underlyingCode"] == "2330"

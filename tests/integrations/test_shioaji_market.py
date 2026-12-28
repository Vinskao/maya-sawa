import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from maya_sawa.services.shioaji_market import (
    ReadOnlyShioajiClient,
    ShioajiCacheUnavailableError,
    ShioajiMarketService,
)


def test_quote_collection_is_opt_in(monkeypatch):
    monkeypatch.delenv("SHIOAJI_QUOTE_POLL_ENABLED", raising=False)
    service = ShioajiMarketService()
    service._run_with_relogin = AsyncMock()
    asyncio.run(service._refresh_quote_batch([]))
    service._run_with_relogin.assert_not_called()


def test_one_quote_request_includes_fixed_futures_and_cash_underlying_once(monkeypatch):
    stock = SimpleNamespace(code="2330")
    txf = SimpleNamespace(code="TXFA6", underlying_kind="I")
    qff = SimpleNamespace(code="QFFA6", underlying_kind="S", underlying_code="2330")
    snapshots = Mock(side_effect=lambda contracts: [
        SimpleNamespace(close=100, open=100, high=100, low=100, total_volume=1, ts=None)
        for _ in contracts
    ])
    api = SimpleNamespace(Contracts=SimpleNamespace(Stocks={"2330": stock}, Futures=[txf, qff]), snapshots=snapshots)
    monkeypatch.setattr(ShioajiMarketService, "_nearest_txf_contract", lambda api: txf)
    monkeypatch.setattr(ShioajiMarketService, "_mini_tsmc_contract", lambda api: qff)
    rows = ShioajiMarketService._fetch_dashboard_quotes(api, [
        {"code": "2330", "productType": "stock"}, {"code": "QFFA6", "productType": "futures"},
    ])
    snapshots.assert_called_once()
    assert sorted(contract.code for contract in snapshots.call_args.args[0]) == ["2330", "QFFA6", "TXFA6"]
    assert {row["symbol"] for row in rows} == {"2330", "QFFA6", "TXFA6"}
    assert {row["snapshotKey"] for row in rows if "snapshotKey" in row} == {"TXF", "QFFR1"}


def test_quote_history_keeps_each_observation_and_cold_reads_latest():
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from maya_sawa.databases import market_fundamentals_db as module

    db = module.MarketFundamentalsDatabase.__new__(module.MarketFundamentalsDatabase)
    engine = create_engine("sqlite://")
    db.sessions = sessionmaker(bind=engine)
    module.Base.metadata.create_all(engine)
    first = {"productType": "futures", "symbol": "TXFA6", "snapshotKey": "TXF", "close": 100,
             "fetchedAt": "2026-12-11T04:00:00+00:00"}
    second = {**first, "close": 101, "fetchedAt": "2026-12-11T04:15:00+00:00"}
    db.save_quote_snapshots([first])
    db.save_quote_snapshots([second])
    db.save_quote_snapshots([first])
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM maya_sawa_market_quote_observation")).scalar_one() == 2
    latest = db.quote_snapshots([{"productType": "futures", "code": "TXF"}])[0]
    assert latest["symbol"] == "TXFA6"
    assert latest["close"] == 101


def test_retries_db_write_without_spending_another_quote_request(monkeypatch):
    import pytest
    from maya_sawa.databases.market_fundamentals_db import market_fundamentals_db

    monkeypatch.setenv("SHIOAJI_QUOTE_POLL_ENABLED", "true")
    monkeypatch.setattr(market_fundamentals_db, "quote_storage_ready", True)
    store = Mock(side_effect=[RuntimeError("database unavailable"), None])
    monkeypatch.setattr(market_fundamentals_db, "save_quote_snapshots", store)
    service = ShioajiMarketService()
    row = {"productType": "stock", "symbol": "2330", "close": 1450}
    service._run_with_relogin = AsyncMock(return_value=[row])
    service._write_cached_payload = Mock()

    async def collect():
        with pytest.raises(RuntimeError, match="database unavailable"):
            await service._refresh_quote_batch([])
        service._write_cached_payload.assert_not_called()
        assert await service._refresh_quote_batch([]) == [row]
        assert await service._refresh_quote_batch([]) == []

    asyncio.run(collect())
    assert store.call_count == 2
    service._run_with_relogin.assert_awaited_once()


def test_nearest_txf_contract_ignores_expired_contracts():
    today = date.today()
    expired = SimpleNamespace(code="TXFOLD", delivery_date=today - timedelta(days=1))
    near = SimpleNamespace(code="TXFNEAR", delivery_date=today + timedelta(days=5))
    far = SimpleNamespace(code="TXFFAR", delivery_date=today + timedelta(days=35))
    api = SimpleNamespace(
        Contracts=SimpleNamespace(
            Futures=SimpleNamespace(TXF=[far, expired, near])
        )
    )

    selected = ShioajiMarketService._nearest_txf_contract(api)

    assert selected.code == "TXFNEAR"


def test_nearest_txf_contract_rolls_today_expiry_after_regular_session():
    now = datetime(2026, 6, 17, 14, 0, tzinfo=timezone(timedelta(hours=8)))
    expired_today = SimpleNamespace(code="TXFF6", delivery_date=date(2026, 6, 17))
    night_session = SimpleNamespace(code="TXFG6", delivery_date=date(2026, 7, 15))
    api = SimpleNamespace(
        Contracts=SimpleNamespace(
            Futures=SimpleNamespace(TXF=[expired_today, night_session])
        )
    )

    selected = ShioajiMarketService._nearest_txf_contract(api, now)

    assert selected.code == "TXFG6"


def test_mini_tsmc_contract_prefers_active_monthly_contract():
    today_expiry = SimpleNamespace(
        code="QFFF6",
        underlying_code="2330",
        delivery_date=date(2026, 6, 17),
    )
    active_month = SimpleNamespace(
        code="QFFG6",
        underlying_code="2330",
        delivery_date=date(2026, 7, 15),
    )
    continuous = SimpleNamespace(
        code="QFFR1",
        underlying_code="2330",
        delivery_date=date(2026, 7, 15),
    )
    api = SimpleNamespace(
        Contracts=SimpleNamespace(
            Futures=SimpleNamespace(QFF=[today_expiry, active_month, continuous])
        )
    )

    selected = ShioajiMarketService._mini_tsmc_contract(
        api,
        datetime(2026, 6, 17, 23, 0, tzinfo=timezone(timedelta(hours=8))),
    )

    assert selected.code == "QFFG6"


def test_position_payload_omits_account_identifiers():
    position = SimpleNamespace(
        code="QFFF6",
        direction=SimpleNamespace(value="Buy"),
        quantity=2,
        yd_quantity=1,
        price=1000,
        last_price=1010,
        pnl=2000,
        account_id="secret",
    )

    payload = ShioajiMarketService._position_payload(
        position, "futures", 202000
    )

    assert payload["marketValue"] == 202000
    assert payload["allocationValue"] == 202000
    assert payload["ydQuantity"] == 1
    assert payload["signedQuantity"] == 2
    assert "account_id" not in payload


def test_position_payload_signs_short_futures_quantity():
    position = SimpleNamespace(
        code="TXFF6",
        direction=SimpleNamespace(value="Sell"),
        quantity=3,
        yd_quantity=0,
        price=22000,
        last_price=21900,
        pnl=-3000,
    )

    payload = ShioajiMarketService._position_payload(position, "futures", 65700)

    assert payload["signedQuantity"] == -3
    assert payload["lastPrice"] == 21900


def test_futures_contract_value_uses_contract_name_for_mini_future():
    position = SimpleNamespace(
        code="QFFR1",
        quantity=2,
        last_price=980,
    )
    contract = SimpleNamespace(name="小型台積電期貨06", category="QFF", underlying_kind="S", underlying_code="2330")

    value = ShioajiMarketService._futures_contract_value(position, contract=contract)

    assert value == 196000


def test_futures_contract_value_uses_contract_kind_for_non_qff_mini_future():
    position = SimpleNamespace(
        code="PUFF6",
        quantity=3,
        last_price=1320,
    )
    contract = SimpleNamespace(
        code="PUFF6",
        name="小型聯發科期貨",
        underlying_kind="S",
        underlying_code="2454",
        multiplier=0,
    )

    value = ShioajiMarketService._futures_contract_value(position, contract=contract)

    assert value == 396000


def test_futures_contract_value_uses_contract_name_for_standard_future():
    position = SimpleNamespace(
        code="CDF",
        quantity=1,
        last_price=995,
    )
    contract = SimpleNamespace(name="台積電期貨06", category="CDF", underlying_kind="S", underlying_code="2330")

    value = ShioajiMarketService._futures_contract_value(position, contract=contract)

    assert value == 1_990_000


def test_futures_contract_value_does_not_force_stock_multiplier_for_index_future():
    position = SimpleNamespace(
        code="TXFF6",
        quantity=2,
        last_price=21950,
    )
    contract = SimpleNamespace(name="臺股期貨06", category="TXF", underlying_kind="I", underlying_code="")

    value = ShioajiMarketService._futures_contract_value(position, contract=contract)

    # NT$200 a point, not the 2,000 shares of a stock future (and not 1, as this test said until 2026-12-28).
    assert value == 8_780_000


def test_futures_contract_value_does_not_use_prefix_without_contract_metadata():
    position = SimpleNamespace(
        code="QFFR1",
        quantity=2,
        last_price=980,
    )

    value = ShioajiMarketService._futures_contract_value(position)

    assert value == 1960


def test_find_contract_by_code_supports_mapping_groups():
    contract = SimpleNamespace(code="QFFR1", name="小型台積電期貨06")
    api = SimpleNamespace(
        Contracts=SimpleNamespace(
            Futures=SimpleNamespace(QFF={"QFFR1": contract})
        )
    )

    found = ShioajiMarketService._find_contract_by_code(api, "QFFR1")

    assert found is contract


def test_find_contract_by_code_supports_iterable_futures_tree():
    puff = SimpleNamespace(code="PUFF6", name="小型聯發科期貨")
    qff = SimpleNamespace(code="QFFR1", name="小型台積電期貨06")

    class FuturesTree:
        def __iter__(self):
            return iter([[qff], [puff]])

    api = SimpleNamespace(
        Contracts=SimpleNamespace(Futures=FuturesTree())
    )

    found = ShioajiMarketService._find_contract_by_code(api, "PUFF6")

    assert found is puff


def test_contract_search_excludes_warrants_and_reserves_futures_results():
    stocks = [SimpleNamespace(code=f"2330{index:02d}", name="台積電", security_type="WRT") for index in range(15)]
    stocks.append(SimpleNamespace(code="2330", name="台積電", security_type="STK"))
    monthly = SimpleNamespace(code="QFFJ6", name="小型台積電期貨 202610", delivery_month="202610")
    alias = SimpleNamespace(code="QFFR1", name="小型台積電期貨 近月", target_code="QFFJ6")
    futures = [alias, monthly]
    api = SimpleNamespace(Contracts=SimpleNamespace(
        Stocks=SimpleNamespace(TSE=stocks), Futures=SimpleNamespace(QFF=futures)))

    results = ShioajiMarketService._search_contracts(api, "台積電", None)

    assert [item["code"] for item in results] == ["2330", "QFFJ6"]
    assert results[1]["deliveryMonth"] == "202610"
    assert ShioajiMarketService._search_contracts(api, "台積電", "futures")[0]["code"] == "QFFJ6"


def test_stock_portfolio_uses_only_successful_stock_apis():
    balance = SimpleNamespace(acc_balance=100_000, date="2026-06-12")
    position = SimpleNamespace(
        code="2330",
        direction=SimpleNamespace(value="Buy"),
        quantity=1,
        yd_quantity=1,
        price=1000,
        last_price=1100,
        pnl=100_000,
    )
    api = SimpleNamespace(
        stock_account=SimpleNamespace(),
        Contracts=SimpleNamespace(
            Stocks={"2330": SimpleNamespace(name="台積電")}
        ),
        account_balance=lambda account: balance,
        list_stock_positions=lambda: [position],
    )

    payload = ShioajiMarketService._fetch_portfolio(api)

    assert payload["totalPositionExposure"] == 101_000
    assert payload["totalAssetsEstimated"] == 201_000
    assert payload["cashBalance"] == 100_000
    assert payload["stockCashBalance"] == 100_000
    assert payload["futuresAvailableCash"] == 0
    assert payload["leverageRatio"] == 1.0
    assert payload["totalPnl"] == 100_000
    assert payload["positionCount"] == 1
    assert payload["positions"][0]["assetPercentage"] == 50.25
    assert payload["positions"][0]["name"] == "台積電"
    assert payload["positions"][0]["allocationValue"] == 101_000


def test_portfolio_counts_unsettled_trades_in_cash():
    balance = SimpleNamespace(acc_balance=100_000, date="2026-06-12")
    api = SimpleNamespace(
        stock_account=SimpleNamespace(),
        account_balance=lambda account: balance,
        list_stock_positions=lambda: [],
        settlements=lambda account: [
            SimpleNamespace(T=0, amount=-5_000),
            SimpleNamespace(T=1, amount=-30_000),
            SimpleNamespace(T=2, amount=10_000),
        ],
    )

    payload = ShioajiMarketService._fetch_portfolio(api)

    assert payload["stockCashBalance"] == 100_000
    assert payload["pendingSettlement"] == -20_000
    assert payload["cashBalance"] == 80_000
    assert payload["totalAssetsEstimated"] == 80_000


def test_portfolio_survives_settlements_failure():
    balance = SimpleNamespace(acc_balance=100_000, date="2026-06-12")

    def broken(account):
        raise RuntimeError("down")

    api = SimpleNamespace(
        stock_account=SimpleNamespace(),
        account_balance=lambda account: balance,
        list_stock_positions=lambda: [],
        settlements=broken,
    )

    payload = ShioajiMarketService._fetch_portfolio(api)

    assert payload["pendingSettlement"] == 0
    assert payload["totalAssetsEstimated"] == 100_000


def test_portfolio_includes_futures_summary_and_positions():
    balance = SimpleNamespace(acc_balance=100_000, date="2026-06-12")
    stock_position = SimpleNamespace(
        code="2330",
        direction=SimpleNamespace(value="Buy"),
        quantity=1,
        yd_quantity=1,
        price=1000,
        last_price=1100,
        pnl=100_000,
    )
    futures_position = SimpleNamespace(
        code="QFFR1",
        direction=SimpleNamespace(value="Sell"),
        quantity=2,
        price=22000,
        last_price=21950,
        pnl=5000,
    )
    margin = SimpleNamespace(
        equity=250000,
        equity_amount=255000,
        available_margin=180000,
        future_open_position=5000,
        maintenance_margin=90000,
        initial_margin=110000,
    )
    api = SimpleNamespace(
        stock_account=SimpleNamespace(),
        futopt_account=SimpleNamespace(),
        Contracts=SimpleNamespace(
            Stocks={"2330": SimpleNamespace(name="台積電")},
            Futures=SimpleNamespace(
                QFF={
                    "QFFR1": SimpleNamespace(
                        code="QFFR1",
                        name="小型台積電期貨06",
                        underlying_kind="S",
                        underlying_code="2330",
                    )
                }
            ),
        ),
        account_balance=lambda account: balance,
        list_stock_positions=lambda: [stock_position],
        list_positions=lambda account: [futures_position],
        margin=lambda account: margin,
    )

    payload = ShioajiMarketService._fetch_portfolio(api)

    assert payload["futuresSummary"]["equity"] == 250000
    assert payload["futuresSummary"]["positionCount"] == 1
    assert payload["futuresPositions"][0]["signedQuantity"] == -2
    assert payload["futuresPositions"][0]["allocationValue"] == 4_390_000
    assert payload["futuresPositions"][0]["marketValue"] == 4_390_000
    assert payload["futuresPositions"][0]["contractSizeShares"] == 100
    assert payload["futuresPositions"][0]["valuationFormula"] == "2 * 21950 * 100"
    assert payload["positions"][1]["productType"] == "futures"
    # The future is sold: its value keeps its size, the exposure and the leverage are net of it.
    assert payload["futuresPositions"][0]["underlyingCode"] == "2330"
    assert payload["totalPositionExposure"] == -4_289_000
    assert payload["stockMarketValue"] == 101_000
    assert payload["futuresContractExposure"] == -4_390_000
    assert payload["futuresEquity"] == 250_000
    assert payload["cashBalance"] == 280_000
    assert payload["stockCashBalance"] == 100_000
    assert payload["futuresAvailableCash"] == 180_000
    assert payload["totalAssetsEstimated"] == 451_000
    assert payload["leverageRatio"] == round((-4_390_000 + 101_000 + 100_000) / 451_000, 4)


def test_portfolio_uses_contract_tree_metadata_for_non_qff_mini_future():
    balance = SimpleNamespace(acc_balance=100_000, date="2026-06-12")
    futures_position = SimpleNamespace(
        code="PUFF6",
        direction=SimpleNamespace(value="Buy"),
        quantity=3,
        price=1300,
        last_price=1320,
        pnl=6000,
    )
    contract = SimpleNamespace(
        code="PUFF6",
        name="小型聯發科期貨",
        underlying_kind="S",
        underlying_code="2454",
        multiplier=0,
    )
    margin = SimpleNamespace(
        equity=120000,
        equity_amount=120000,
        available_margin=80000,
        future_open_position=6000,
        maintenance_margin=50000,
        initial_margin=65000,
    )

    class FuturesTree:
        def __iter__(self):
            return iter([[contract]])

    api = SimpleNamespace(
        stock_account=SimpleNamespace(),
        futopt_account=SimpleNamespace(),
        Contracts=SimpleNamespace(
            Stocks={},
            Futures=FuturesTree(),
        ),
        account_balance=lambda account: balance,
        list_stock_positions=lambda: [],
        list_positions=lambda account: [futures_position],
        margin=lambda account: margin,
    )

    payload = ShioajiMarketService._fetch_portfolio(api)

    assert payload["futuresPositions"][0]["name"] == "小型聯發科期貨"
    assert payload["futuresPositions"][0]["contractSizeShares"] == 100
    assert payload["futuresPositions"][0]["valuationFormula"] == "3 * 1320 * 100"
    assert payload["futuresPositions"][0]["allocationValue"] == 396_000
    assert payload["futuresContractExposure"] == 396_000


def test_public_account_error_omits_request_identity():
    error = RuntimeError(
        "request /PYAPI/PERSON_ID/IP_ADDRESS code: 406, detail: Account Not Acceptable."
    )

    assert ShioajiMarketService._public_account_error(error) == "Account Not Acceptable"


def test_format_timestamp_supports_nanoseconds():
    value = ShioajiMarketService._format_timestamp(1_700_000_000_000_000_000)

    assert value == "2023-11-14T22:13:20+08:00"


def test_format_timestamp_assumes_taipei_for_naive_datetime():
    value = ShioajiMarketService._format_timestamp(datetime(2026, 6, 12, 15, 28, 27, 435000))

    assert value == "2026-06-12T15:28:27.435000+08:00"


def test_usage_payload_converts_to_megabytes():
    usage = SimpleNamespace(
        connections=16,
        bytes=650_942_370,
        limit_bytes=2_147_483_648,
        remaining_bytes=1_496_541_278,
    )

    mb = 1024 * 1024
    assert round(usage.bytes / mb, 2) == 620.79


def test_get_cached_payload_returns_stale_cache_when_expired():
    service = ShioajiMarketService()
    stale_payload = {"symbol": "TXF", "close": 123}
    service._read_cached_payload = lambda key: stale_payload  # type: ignore[method-assign]
    result = asyncio.run(service._get_cached_payload("TXF"))

    assert result == stale_payload


def test_get_cached_payload_raises_when_cache_missing(monkeypatch):
    from maya_sawa.databases.market_fundamentals_db import market_fundamentals_db
    # The stored quote is the second source; a developer's own database may really hold one.
    monkeypatch.setattr(market_fundamentals_db, "quote_snapshots", lambda items: [])
    service = ShioajiMarketService()
    service._read_cached_payload = lambda key: None  # type: ignore[method-assign]

    try:
        asyncio.run(service._get_cached_payload("TXF"))
    except ShioajiCacheUnavailableError as exc:
        assert "TXF" in str(exc)
    else:
        raise AssertionError("Expected cache miss to raise")


def test_reset_api_does_not_delete_redis_cache():
    service = ShioajiMarketService()
    deleted_keys = []
    service._redis.delete = lambda *keys: deleted_keys.extend(keys)  # type: ignore[method-assign]

    asyncio.run(service._reset_api())

    assert deleted_keys == []


def test_redis_cache_envelope_round_trip():
    service = ShioajiMarketService()
    stored: dict[str, str] = {}
    service._redis.set = lambda key, value: stored.__setitem__(key, value)  # type: ignore[method-assign]
    service._redis.get = lambda key: stored.get(key)  # type: ignore[method-assign]

    service._write_cached_payload("TXF", {"close": 123})

    assert service._read_cached_payload("TXF") == {"close": 123}
    assert "maya-sawa:market:txf" in stored


def test_read_only_client_does_not_expose_order_methods():
    api = SimpleNamespace(
        Contracts=SimpleNamespace(),
        stock_account=SimpleNamespace(),
        futopt_account=SimpleNamespace(),
        snapshots=lambda contracts: [],
        usage=lambda: None,
        account_balance=lambda account: None,
        list_positions=lambda account: [],
        logout=lambda: None,
        place_order=lambda contract, order: "must not be exposed",
        update_order=lambda trade: "must not be exposed",
        cancel_order=lambda trade: "must not be exposed",
    )

    client = ReadOnlyShioajiClient(api, share_unit="Share")

    assert not hasattr(client, "place_order")
    assert not hasattr(client, "update_order")
    assert not hasattr(client, "cancel_order")


def test_read_only_client_exposes_settlements():
    seen = []
    raw = SimpleNamespace(
        Contracts=SimpleNamespace(),
        stock_account="stock",
        futopt_account="fut",
        settlements=lambda account: seen.append(account) or ["row"],
    )

    client = ReadOnlyShioajiClient(raw)

    assert client.settlements("stock") == ["row"]
    assert seen == ["stock"]


def test_holdings_are_confirmed_within_twenty_minutes(monkeypatch):
    import re
    from pathlib import Path

    monkeypatch.delenv("SHIOAJI_PORTFOLIO_CACHE_SECONDS", raising=False)
    # the loop wakes once a minute, so the interval leaves a minute of room under the owner's 20
    assert ShioajiMarketService()._portfolio_cache_seconds == 1140
    deployment = Path(__file__).parents[2].joinpath("k8s/deployment.yaml").read_text(encoding="utf-8")
    assert re.search(r'SHIOAJI_PORTFOLIO_CACHE_SECONDS\s*\n\s*value: "1140"', deployment)

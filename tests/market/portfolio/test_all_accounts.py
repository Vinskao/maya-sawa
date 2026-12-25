"""Every account the owner has is in the total and in the return (docs/BROKER_ACCOUNTS.md)."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import market
from maya_sawa.databases.ibkr_research_db import IbkrResearchDatabase
from maya_sawa.databases.portfolio_history_db import BROKERS, broker_snapshot_values
from maya_sawa.services import ibkr_market
from maya_sawa.services.account_series import collect
from maya_sawa.services.schwab_account import merge_cash_into_portfolio

CASH = {"valuedAt": "2026-10-01T00:00:00+00:00", "totalValue": 500.0, "cash": 500.0, "source": "manual"}


def test_cash_outside_the_brokers_joins_the_total_and_never_expires():
    before = {"totalAssetsEstimated": 1000.0, "cashBalance": 100.0, "summaryFormulas": {"totalAssetsEstimated": "TW 1,000", "cashBalance": "TW 100"},
              "regions": {"total": {"cash": 100.0, "totalAssets": 1000.0, "totalPnl": 5, "leverage": 1}}}
    after = merge_cash_into_portfolio(before, CASH)
    assert (after["totalAssetsEstimated"], after["cashBalance"]) == (1500.0, 600.0)
    assert after["regions"]["cash"] == {"cash": 500.0, "totalAssets": 500.0, "totalPnl": None, "leverage": None}
    assert after["regions"]["total"] == {"cash": 600.0, "totalAssets": 1500.0, "totalPnl": 5, "leverage": 1}
    assert after["summaryFormulas"]["totalAssetsEstimated"] == "TW 1,000 + Cash 500"
    assert merge_cash_into_portfolio({"totalAssetsEstimated": 1000.0}, None) == {"totalAssetsEstimated": 1000.0}


def test_cash_is_entered_in_taiwan_dollars():
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    assert BROKERS["cash"] == "TWD" and broker_snapshot_values("cash", {"totalValue": 1}, now)["currency"] == "TWD"


def test_ibkr_own_daily_value_wins_over_what_we_happened_to_record():
    daily = [{"date": "2026-10-12", "usdTwd": None, "ibkr": None, "binance": None},
             {"date": "2026-10-16", "usdTwd": 32.4, "ibkr": 20.0, "binance": None},
             {"date": "2026-12-25", "usdTwd": 33.0, "ibkr": 30.0, "binance": 4.0}]
    accounts, fx = collect(daily, {"2026-10-09": 10.0, "2026-10-16": 21.0}, {"cash": [CASH], "schwab": []}, BROKERS)
    assert accounts["ibkr"].points == [("2026-10-09", 10.0), ("2026-10-16", 21.0), ("2026-12-25", 30.0)]
    assert accounts["binance"].points == [("2026-12-25", 4.0)]
    assert accounts["cash"] == ("TWD", [("2026-10-01", 500.0)]) and accounts["schwab"].points == []
    assert fx == [("2026-10-16", 32.4), ("2026-12-25", 33.0)]


class History:
    def history(self, limit):
        return [{"date": "2026-12-24", "totalAssets": 1000.0}, {"date": "2026-12-25", "totalAssets": 900.0}]

    def daily_account_values(self):
        return []

    def broker_snapshots(self, broker, limit):
        return [CASH] if broker == "cash" else []


def research_db():
    return IbkrResearchDatabase(engine=create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}))


def test_the_answer_says_what_the_return_is_made_of_without_amounts(monkeypatch):
    monkeypatch.setattr(market, "portfolio_history_db", History())
    monkeypatch.setattr("maya_sawa.databases.ibkr_research_db.get_ibkr_research_db", research_db)
    answer = asyncio.run(market._portfolio_history(90))
    assert [r["returnPercent"] for r in answer["returnHistory"]] == [0, -6.6667]
    assert answer["returnBasis"] == {"accounts": ["sinopac", "cash"], "estimated": []}
    assert "500" not in json.dumps([answer["returnHistory"], answer["returnBasis"]])


def test_a_missing_account_is_an_error_not_a_smaller_total(monkeypatch):
    # Until 2026-12-25 a failure here left a Taiwan-only return on the page, and nobody could see it.
    class Broken(History):
        def broker_snapshots(self, broker, limit):
            raise RuntimeError("database down")
    monkeypatch.setattr(market, "portfolio_history_db", Broken())
    monkeypatch.setattr("maya_sawa.databases.ibkr_research_db.get_ibkr_research_db", research_db)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(market._portfolio_history(90))
    assert refused.value.status_code == 503


def test_ibkr_daily_value_is_read_about_once_a_day(monkeypatch):
    db, posted = research_db(), []
    answers = [{"nav": {"freq": "D", "dates": ["20261224", "20261225"], "data": [{"baseCurrency": "USD", "navs": [50.0, 60.0]}]}}]

    class Reply:
        def raise_for_status(self): pass
        def json(self): return answers[0]

    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, json=None):
            posted.append((url.rsplit("/v1/api", 1)[1], json))
            return Reply()

    monkeypatch.setenv("IBKR_ACCOUNT_ID", "U-secret")
    monkeypatch.setattr(ibkr_market, "get_ibkr_research_db", lambda: db)
    service = ibkr_market.IbkrMarketService()
    monkeypatch.setattr(service, "_client", lambda: Client())
    now = datetime.now(timezone.utc)
    assert asyncio.run(service.refresh_performance(now))
    assert posted == [("/pa/performance", {"acctIds": ["U-secret"], "period": "1Y"})]
    saved = db.latest("ACCOUNT", "PRIVATE", "performance")["payload"]
    assert saved == {"currency": "USD", "nav": {"2026-12-24": 50.0, "2026-12-25": 60.0}}   # no account number
    assert not asyncio.run(service.refresh_performance(now + timedelta(hours=19)))
    answers[0] = {"error": "not ready"}
    assert not asyncio.run(service.refresh_performance(now + timedelta(hours=21))) and len(posted) == 2
    assert db.latest("ACCOUNT", "PRIVATE", "performance")["payload"] == saved                    # a failure keeps the last answer

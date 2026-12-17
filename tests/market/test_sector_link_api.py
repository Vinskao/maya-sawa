import asyncio
import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from maya_sawa.api import market
from maya_sawa.databases.sector_link_db import SectorLinkDatabase
from maya_sawa.services import sector_linkage

DEFAULTS = [{"id": "power", "name": "電力", "us": [{"symbol": "VST", "name": "Vistra"}],
             "tw": [{"code": "1519", "name": "華城", "yahoo": "1519.TW"}]},
            {"id": "memory", "name": "記憶體", "us": [{"symbol": "MU", "name": "Micron"}],
             "tw": [{"code": "2408", "name": "南亞科", "yahoo": "2408.TW"}]}]
WITH_ETN = {**DEFAULTS[0], "us": DEFAULTS[0]["us"] + [{"symbol": "ETN", "name": "Eaton"}]}


@pytest.fixture
def database(tmp_path):
    return SectorLinkDatabase(create_engine(f"sqlite:///{tmp_path / 'links.db'}"), defaults=lambda: DEFAULTS)


@pytest.fixture
def client(database, monkeypatch):
    monkeypatch.setattr(market, "sector_link_db", database)
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"k").hexdigest())
    app = FastAPI()
    app.include_router(market.router)
    return TestClient(app), app


def ids(api):
    return [s["id"] for s in api.get("/market/dashboard/sector-links").json()["sectors"]]


def test_the_bundled_list_is_served_until_someone_edits_it(client):
    api, _ = client
    assert ids(api) == ["power", "memory"]


def test_only_the_owner_edits_and_the_other_sectors_stay(client):
    api, app = client
    assert api.put("/market/dashboard/sector-links/power", json=WITH_ETN).status_code == 401
    app.dependency_overrides[market.analysis_editor] = lambda: "owner"
    assert api.put("/market/dashboard/sector-links/power", json=WITH_ETN).status_code == 200
    sectors = api.get("/market/dashboard/sector-links").json()["sectors"]
    assert [s["id"] for s in sectors] == ["power", "memory"]
    assert [m["symbol"] for m in sectors[0]["us"]] == ["VST", "ETN"]
    assert api.delete("/market/dashboard/sector-links/memory").status_code == 200
    assert ids(api) == ["power"]
    assert api.delete("/market/dashboard/sector-links/nothing").status_code == 404
    assert api.delete("/market/dashboard/sector-links/power").status_code == 422  # empty would bring the defaults back


def test_the_agent_key_adds_members_but_never_removes(client):
    api, _ = client
    agent = {"x-market-agent-key": "k"}
    assert api.put("/market/dashboard/sector-links/power", json=WITH_ETN, headers=agent).status_code == 200
    assert api.put("/market/dashboard/sector-links/power", json=DEFAULTS[0], headers=agent).status_code == 403
    assert api.delete("/market/dashboard/sector-links/power", headers=agent).status_code == 403


@pytest.mark.parametrize("bad", [
    {**DEFAULTS[0], "id": "other"},
    {**DEFAULTS[0], "name": " "},
    {**DEFAULTS[0], "us": []},
    {**DEFAULTS[0], "us": [{"symbol": "vst;x", "name": "x"}]},
    {**DEFAULTS[0], "tw": [{"code": "1519", "name": "華城", "yahoo": "1519"}]},
    {**DEFAULTS[0], "tw": [{"code": "1519", "name": "華城", "yahoo": "2330.TW"}]},
])
def test_invalid_sectors_are_rejected(client, bad):
    api, app = client
    app.dependency_overrides[market.analysis_editor] = lambda: "owner"
    assert api.put("/market/dashboard/sector-links/power", json=bad).status_code == 422


def test_the_monitor_reads_the_edited_list(database):
    database.save(WITH_ETN)
    moves = {"ETN": (date(2026, 12, 16), 5.0), "1519.TW": (date(2026, 12, 17), 5.0)}
    monitor = sector_linkage.SectorLinkageMonitor(load=database.list, fetch=moves.get, store=False, send=lambda a: True)
    [alert] = asyncio.run(monitor.check(datetime(2026, 12, 17, 10, 0, tzinfo=ZoneInfo("Asia/Taipei"))))
    assert "ETN Eaton" in alert["body"]

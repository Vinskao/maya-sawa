import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.institutional_total_db import InstitutionalTotalDatabase
from maya_sawa.services import institutional_total as it

FIXTURE = Path(__file__).parent.parent / "fixtures" / "twse" / "bfi82u_20261204.json"
YI = 100_000_000


def _points(foreign_yi, prior=None):
    """oldest -> newest; prior is a list of earlier foreign nets in 億."""
    values = list(prior or []) + [foreign_yi]
    return [{"date": f"2026-11-{i + 1:02d}", "foreign": v * YI, "trust": 74 * YI, "dealer": -49 * YI} for i, v in enumerate(values)]


def test_parses_the_real_twse_response():
    row = it.parse_bfi82u(json.loads(FIXTURE.read_text(encoding="utf-8")))
    assert row == {"date": "2026-12-04", "foreign": -41_218_359_239, "trust": 7_405_251_221,
                   "dealer": -4_921_278_086, "total": -38_734_386_104}
    assert row["foreign"] + row["trust"] + row["dealer"] == row["total"]


def test_a_holiday_or_unpublished_day_is_not_a_row():
    assert it.parse_bfi82u({"stat": "很抱歉，沒有符合條件的資料!"}) is None
    assert it.parse_bfi82u({"stat": "OK", "data": []}) is None


def test_big_means_large_in_yuan_and_large_against_the_recent_average():
    calm = [100, -100] * 10
    assert it.classify(_points(-412, calm))["level"] == "big-sell"
    assert it.classify(_points(412, calm))["level"] == "big-buy"
    assert it.classify(_points(-120, calm))["level"] == "sell"          # under 1.5x the 100億 average
    assert it.classify(_points(-90, [30, -30] * 10))["level"] == "sell"  # 3x the average but under the 100億 floor
    assert it.classify(_points(0.4, calm))["level"] == "flat"


def test_with_little_history_only_the_absolute_size_counts():
    assert it.classify(_points(-250, [10, -20]))["level"] == "big-sell"
    assert it.classify(_points(-150, [10, -20]))["level"] == "sell"


def test_counts_consecutive_days_on_the_same_side():
    points = _points(-300, [50, -60, -70, -80])
    result = it.classify(points)
    assert result["streak"] == 4 and result["foreignYi"] == -300
    assert it.classify(_points(-300, [-60, 70]))["streak"] == 1


def test_trust_is_also_measured_against_its_own_recent_average():
    points = _points(-412, [100, -100] * 10)
    for p in points[:-1]:
        p["trust"] = 20 * YI
    assert it.classify(points)["trustRatio"] == 3.7          # 74億 against a 20億 average
    assert it.classify(_points(-412, [100] * 2))["trustRatio"] is None   # too little history


def test_wording_for_messages_and_the_homepage():
    reading, spoken = it.describe(_points(-412, [100, -100] * 10))
    assert reading.splitlines()[0] == "外資現貨（11/21）大賣超 412 億元：約為近 20 日平均單日淨額的 4.1 倍，連續 2 日賣超。"
    assert "投信買超 74 億元，自營商賣超 49 億元。" in reading
    assert spoken.startswith("外資現貨大賣超 412 億元")
    streak_reading, _ = it.describe(_points(-300, [50, -60, -70, -80, -90]))
    assert "連續 5 日賣超" in streak_reading
    assert it.describe([]) is None


def _db():
    return InstitutionalTotalDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


def test_database_keeps_one_row_per_day_oldest_first():
    db = _db()
    row = it.parse_bfi82u(json.loads(FIXTURE.read_text(encoding="utf-8")))
    db.upsert({**row, "date": "2026-12-03"})
    db.upsert(row)
    db.upsert({**row, "foreign": -1})  # the same day again replaces, never duplicates
    points = db.recent(date(2026, 12, 4), 30)
    assert [p["date"] for p in points] == ["2026-12-03", "2026-12-04"]
    assert points[-1]["foreign"] == -1


def test_collector_stores_trading_days_and_skips_weekends_and_holidays():
    asyncio.run(_collector_scenario())


async def _collector_scenario():
    body = FIXTURE.read_text(encoding="utf-8")
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        day = request.url.params["dayDate"]
        asked.append(day)
        if day == "20261204":
            return httpx.Response(200, text=body)
        return httpx.Response(200, json={"stat": "很抱歉，沒有符合條件的資料!"})

    db = _db()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        stored = await it.collect(client, db, date(2026, 12, 7), days=4, gap=0)  # Mon 12/7 back to Fri 12/4
    assert stored == 1
    assert "20261205" not in asked and "20261206" not in asked  # Saturday and Sunday are never requested
    assert db.recent(date(2026, 12, 7), 10)[0]["date"] == "2026-12-04"
    asked.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await it.collect(client, db, date(2026, 12, 7), days=4, gap=0)
    assert "20261204" not in asked  # a stored day is not requested again


def test_api_serves_the_series_the_verdict_and_the_sentence(monkeypatch):
    from maya_sawa.api import market as api
    from maya_sawa.databases import institutional_total_db as module
    db = _db()
    for i, foreign in enumerate([100, -100] * 10 + [-412]):
        day = date(2026, 11, 1 + i) if i < 30 else date(2026, 12, 1)
        db.upsert({"date": day.isoformat(), "foreign": foreign * YI, "trust": 74 * YI, "dealer": -49 * YI, "total": (foreign + 25) * YI})
    monkeypatch.setattr(module, "institutional_total_db", db)
    monkeypatch.setattr(api, "_today_taipei", lambda: date(2026, 11, 21), raising=False)
    result = asyncio.run(api.get_institutional_total(days=30))
    assert result["latest"]["level"] == "big-sell" and result["latest"]["foreignYi"] == -412
    assert result["points"][-1]["foreign"] == -412 * YI
    assert result["line"].startswith("外資現貨（11/21）大賣超 412 億元")
    assert result["source"] == "twse:BFI82U"


def test_api_without_data_says_so_instead_of_failing(monkeypatch):
    from maya_sawa.api import market as api
    from maya_sawa.databases import institutional_total_db as module
    monkeypatch.setattr(module, "institutional_total_db", _db())
    result = asyncio.run(api.get_institutional_total(days=30))
    assert result == {"points": [], "latest": None, "line": None, "source": "twse:BFI82U"}


def test_a_throttled_request_is_retried_once_and_a_real_failure_is_not_stored():
    body = FIXTURE.read_text(encoding="utf-8")
    calls = {"20261204": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        day = request.url.params["dayDate"]
        if day == "20261204":
            calls[day] += 1
            return httpx.Response(429) if calls[day] == 1 else httpx.Response(200, text=body)
        return httpx.Response(503)

    async def run():
        db = _db()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            stored = await it.collect(client, db, date(2026, 12, 4), days=2, gap=0, retry_wait=0, backup=lambda day: None)
        return stored, db

    stored, db = asyncio.run(run())
    assert stored == 1 and calls["20261204"] == 2
    assert [p["date"] for p in db.recent(date(2026, 12, 4), 10)] == ["2026-12-04"]

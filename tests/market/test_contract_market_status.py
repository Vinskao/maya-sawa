"""contracts/market-status.json is shared with the frontend tests; the producer must keep to its shape."""
import json
from datetime import date, timedelta
from pathlib import Path

from maya_sawa.services import market_status as ms

CONTRACT = json.loads((Path(__file__).parents[2] / "contracts" / "market-status.json").read_text(encoding="utf-8"))
ITEM_KEYS = {"id", "href", "level", "dir", "group", "zh", "en"}


def sessions(closes):
    rows, day = [], date(2026, 10, 1)
    for close in closes:
        while day.weekday() > 4:
            day += timedelta(days=1)
        rows.append({"date": day.isoformat(), "close": close, "value": 800.0})
        day += timedelta(days=1)
    return rows


def test_the_sample_shows_every_item_field():
    assert all(set(item) == ITEM_KEYS for item in CONTRACT["items"])


def test_the_producer_returns_exactly_the_shared_shape():
    today = date(2026, 11, 17)
    days = sessions([100.0] * 24) + [{"date": today.isoformat(), "close": 96.0, "value": 1200.0}]
    status = ms.build_status(days, None, [], today)
    assert status["items"]
    assert set(status) | {"checkedAt"} == set(CONTRACT)  # checkedAt is added by the service
    for item in status["items"]:
        assert set(item) == ITEM_KEYS
        assert item["level"] in {"alert", "warn", "info"} and item["dir"] in {"up", "down"} and item["group"] in {"tw", "us"}

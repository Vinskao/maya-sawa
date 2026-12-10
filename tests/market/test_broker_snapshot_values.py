from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from maya_sawa.databases.portfolio_history_db import broker_snapshot_json, broker_snapshot_values

NOW = datetime(2026, 12, 9, 13, 57, tzinfo=timezone.utc)


def test_schwab_example_values_are_accepted():
    values = broker_snapshot_values("schwab", {"totalValue": "10000.50", "cash": 7500.25, "accountMask": "••••1234"}, NOW)
    assert values["total_value"] == Decimal("10000.50")
    assert values["cash"] == Decimal("7500.25")
    assert values["account_mask"] == "1234"
    assert values["currency"] == "USD"
    assert values["source"] == "manual"
    row = broker_snapshot_json(SimpleNamespace(**values))
    assert row["holdings"] == 2500.25


@pytest.mark.parametrize("body", [
    {"cash": 1},
    {"totalValue": "abc"},
    {"totalValue": -1},
    {"totalValue": 10, "cash": 11},
    {"totalValue": "NaN"},
    {"totalValue": 10, "accountMask": "abcd"},
])
def test_bad_values_are_rejected(body):
    with pytest.raises(ValueError):
        broker_snapshot_values("schwab", body, NOW)


def test_unknown_broker_is_rejected():
    with pytest.raises(ValueError, match="unknown broker"):
        broker_snapshot_values("robinhood", {"totalValue": 1}, NOW)


def test_cash_is_optional():
    values = broker_snapshot_values("schwab", {"totalValue": 100}, NOW)
    assert values["cash"] is None
    assert broker_snapshot_json(SimpleNamespace(**values))["holdings"] is None


# 2026-12-11: the card can say when the numbers were true, so yesterday's screenshot lands on yesterday.
def test_valued_at_defaults_to_now_and_created_at_is_always_now():
    values = broker_snapshot_values("schwab", {"totalValue": 100}, NOW)
    assert values["valued_at"] == NOW and values["created_at"] == NOW


def test_valued_at_without_timezone_means_taipei_time():
    values = broker_snapshot_values("schwab", {"totalValue": 100, "valuedAt": "2026-12-09T20:00"}, NOW)
    assert values["valued_at"] == datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    assert values["created_at"] == NOW


def test_valued_at_with_offset_or_z_is_respected():
    z = broker_snapshot_values("schwab", {"totalValue": 100, "valuedAt": "2026-12-09T10:00:00Z"}, NOW)
    assert z["valued_at"] == datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    plus8 = broker_snapshot_values("schwab", {"totalValue": 100, "valuedAt": "2026-12-09T18:00:00+08:00"}, NOW)
    assert plus8["valued_at"] == datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("raw", ["", None, "   "])
def test_blank_valued_at_means_now(raw):
    assert broker_snapshot_values("schwab", {"totalValue": 100, "valuedAt": raw}, NOW)["valued_at"] == NOW


@pytest.mark.parametrize("raw", ["yesterday", "2026-13-40T00:00", "2026-12-10T00:00:00Z", "2024-01-01T00:00"])
def test_bad_future_or_ancient_valued_at_is_rejected(raw):
    with pytest.raises(ValueError, match="valuedAt"):
        broker_snapshot_values("schwab", {"totalValue": 100, "valuedAt": raw}, NOW)


def test_a_few_minutes_of_clock_skew_is_tolerated():
    values = broker_snapshot_values("schwab", {"totalValue": 100, "valuedAt": "2026-12-09T22:00:00+08:00"}, NOW)
    assert values["valued_at"] > NOW - __import__("datetime").timedelta(hours=1)

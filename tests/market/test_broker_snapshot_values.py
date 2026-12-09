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

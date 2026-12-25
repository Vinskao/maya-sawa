"""One NT$ total per day over every account the owner has, and its return (docs/BROKER_ACCOUNTS.md).

Every account counts from the first day. The days before an account's first record use that first record, and the answer
says so ("estimated"), because leaving the account out blames all the losses on the accounts that happen to be recorded
(2026-12-25: the owner asked why the return showed one account only).
Money moved between two of these accounts cancels out; money from outside still looks like a gain or a loss.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
USD_TWD_FALLBACK = 32.0
Points = list[tuple[str, float]]  # (Taipei date, amount), oldest first


class Account(NamedTuple):
    currency: str  # USD or TWD
    points: Points


def snapshot_points(snapshots: list[dict[str, Any]]) -> Points:
    """(Taipei date, amount) per entered snapshot; the last one of a day wins."""
    rows = sorted(snapshots, key=lambda s: datetime.fromisoformat(s["valuedAt"]))
    return sorted({datetime.fromisoformat(s["valuedAt"]).astimezone(TAIPEI).date().isoformat(): float(s["totalValue"])
                   for s in rows}.items())


def _on(points: Points, day: str) -> float:
    """The latest amount on or before the day, else the first one ever."""
    value = points[0][1]
    for at, amount in points:
        if at > day:
            break
        value = amount
    return value


def add_accounts_to_daily_rows(taiwan_rows: list[dict[str, Any]], accounts: dict[str, Account], fx: Points) -> list[dict[str, Any]]:
    """totalAssets = Taiwan + every other account in NT$; each one also as `<name>Assets`."""
    rates = fx or [("", USD_TWD_FALLBACK)]
    out = []
    for row in taiwan_rows:
        parts = {name: round(_on(a.points, row["date"]) * (_on(rates, row["date"]) if a.currency == "USD" else 1), 2)
                 for name, a in accounts.items() if a.points}
        out.append({**row, "taiwanAssets": row["totalAssets"], **{f"{name}Assets": value for name, value in parts.items()},
                    "totalAssets": round(row["totalAssets"] + sum(parts.values()), 2)})
    return out


def combined_return_history(taiwan_rows: list[dict[str, Any]], accounts: dict[str, Account],
                            fx: Points) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(the return since the first day, what it is made of). Percentages and account names only."""
    rows = add_accounts_to_daily_rows(taiwan_rows, accounts, fx)
    used = {name: a for name, a in accounts.items() if a.points}
    first = rows[0]["date"] if rows else ""
    basis = {"accounts": ["sinopac", *used],
             "estimated": [{"account": name, "before": a.points[0][0]} for name, a in used.items() if a.points[0][0] > first]}
    base = rows[0]["totalAssets"] if rows else 0
    if not base:
        return [], basis
    return [{"date": r["date"], "returnPercent": round((r["totalAssets"] / base - 1) * 100, 4)} for r in rows], basis


def collect(daily: list[dict[str, Any]], ibkr_nav: dict[str, float], snapshots: dict[str, list[dict[str, Any]]],
            currencies: dict[str, str]) -> tuple[dict[str, Account], Points]:
    """({account: its values}, USD/TWD per day). IBKR's own daily net value wins over what we happened to record."""
    column = lambda name: [(row["date"], row[name]) for row in daily if row.get(name) is not None]
    accounts = {"ibkr": Account("USD", sorted({**dict(column("ibkr")), **ibkr_nav}.items())),
                "binance": Account("USD", column("binance")),
                **{name: Account(currencies[name], snapshot_points(rows)) for name, rows in snapshots.items()}}
    return accounts, column("usdTwd")


def load(history_db, research_db) -> tuple[dict[str, Account], Points]:
    from ..databases.portfolio_history_db import BROKERS
    saved = research_db.latest("ACCOUNT", "PRIVATE", "performance")
    return collect(history_db.daily_account_values(), ((saved or {}).get("payload") or {}).get("nav") or {},
                   {broker: history_db.broker_snapshots(broker, 1000) for broker in BROKERS}, BROKERS)

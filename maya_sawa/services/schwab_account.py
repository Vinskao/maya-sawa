"""Fold the latest Schwab snapshot (manual or API, USD) into the merged NT$ portfolio.

Schwab joins the `overseas` region next to IBKR. Snapshots older than
SCHWAB_MAX_AGE_DAYS are skipped so a forgotten manual entry never freezes the
total. maya-sawa docs/BROKER_ACCOUNTS.md
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

SCHWAB_MAX_AGE_DAYS = 30


def portfolio_usd_twd(portfolio: dict[str, Any]) -> Optional[float]:
    for key in ("ibkr", "binance"):
        rate = (portfolio.get(key) or {}).get("usdTwdRate")
        if rate:
            return float(rate)
    return None


def merge_schwab_into_portfolio(portfolio: dict[str, Any], snapshot: Optional[dict[str, Any]],
                                now: Optional[datetime] = None) -> dict[str, Any]:
    if not snapshot:
        return portfolio
    now = now or datetime.now(timezone.utc)
    valued_at = datetime.fromisoformat(snapshot["valuedAt"])
    rate = portfolio_usd_twd(portfolio)
    if rate is None or now - valued_at > timedelta(days=SCHWAB_MAX_AGE_DAYS):
        return portfolio
    total_twd = round(snapshot["totalValue"] * rate, 2)
    cash_twd = round(snapshot["cash"] * rate, 2) if snapshot.get("cash") is not None else 0.0

    if portfolio.get("totalAssetsEstimated") is not None:
        portfolio["totalAssetsEstimated"] = round(portfolio["totalAssetsEstimated"] + total_twd, 2)
    if portfolio.get("cashBalance") is not None:
        portfolio["cashBalance"] = round(portfolio["cashBalance"] + cash_twd, 2)

    regions = portfolio.setdefault("regions", {})
    overseas = dict(regions.get("overseas") or {"cash": 0, "totalAssets": 0, "totalPnl": 0, "leverage": None})
    overseas["cash"] = round((overseas.get("cash") or 0) + cash_twd, 2)
    overseas["totalAssets"] = round((overseas.get("totalAssets") or 0) + total_twd, 2)
    regions["overseas"] = overseas
    if "total" in regions:
        regions["total"] = {**regions["total"], "cash": portfolio.get("cashBalance"),
                            "totalAssets": portfolio.get("totalAssetsEstimated")}

    formulas = portfolio.setdefault("summaryFormulas", {})
    for key, amount in (("cashBalance", cash_twd), ("totalAssetsEstimated", total_twd)):
        if formulas.get(key):
            formulas[key] = f"{formulas[key]} + Schwab {int(amount):,}"
    portfolio["schwab"] = {**snapshot, "usdTwdRate": rate, "twd": {"total": total_twd, "cash": cash_twd}}
    note = portfolio.get("valuationNote", "")
    addition = f"Schwab ({snapshot['source']}, {snapshot['valuedAt'][:10]}) @ {rate} USD/TWD"
    portfolio["valuationNote"] = f"{note}; includes {addition}" if note else f"Includes {addition}"
    return portfolio



def schwab_daily_twd(schwab_snapshots: list[dict[str, Any]], usd_twd: float) -> list[tuple[str, float]]:
    """(Taipei date, NT$) per Schwab snapshot, oldest first; later same-day snapshots win."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Taipei")
    return sorted((datetime.fromisoformat(s["valuedAt"]).astimezone(tz).date().isoformat(),
                   round(s["totalValue"] * usd_twd, 2)) for s in schwab_snapshots)


def _carry_forward(rows: list[dict[str, Any]], series: dict[str, list[tuple[str, float]]]):
    """Yield (row, {account: NT$ or None}) with each account's latest value on or before the row's date."""
    pos = {k: 0 for k in series}
    current: dict[str, Optional[float]] = {k: None for k in series}
    for row in rows:
        for k, points in series.items():
            while pos[k] < len(points) and points[pos[k]][0] <= row["date"]:
                current[k] = points[pos[k]][1]
                pos[k] += 1
        yield row, dict(current)


def add_accounts_to_daily_rows(taiwan_rows: list[dict[str, Any]],
                               series: dict[str, list[tuple[str, float]]]) -> list[dict[str, Any]]:
    """totalAssets = Taiwan + every extra account (carried forward, NT$); breakdown as `<name>Assets`."""
    out = []
    for row, values in _carry_forward(taiwan_rows, series):
        extra = {f"{k}Assets": v for k, v in values.items()}
        out.append({**row, "taiwanAssets": row["totalAssets"], **extra,
                    "totalAssets": round(row["totalAssets"] + sum(v or 0.0 for v in values.values()), 2)})
    return out


def combined_return_history(taiwan_rows: list[dict[str, Any]],
                            series: dict[str, list[tuple[str, float]]]) -> list[dict[str, Any]]:
    """Chain-linked daily return of Taiwan + extra accounts, oldest first.

    The day an account first appears its value counts as a deposit, not a gain.
    Deposits inside an account are still unknown and look like returns.
    """
    out: list[dict[str, Any]] = []
    index, prev_total, prev = 1.0, None, {k: None for k in series}
    for row, values in _carry_forward(taiwan_rows, series):
        total = row["totalAssets"] + sum(v or 0.0 for v in values.values())
        if prev_total:
            flow = sum(v for k, v in values.items() if v is not None and prev[k] is None)
            index *= (total - flow) / prev_total
        prev_total, prev = total, values
        out.append({"date": row["date"], "returnPercent": round((index - 1) * 100, 4)})
    return out

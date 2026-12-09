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


def combined_return_history(taiwan_rows: list[dict[str, Any]], schwab_snapshots: list[dict[str, Any]],
                            usd_twd: float) -> list[dict[str, Any]]:
    """Chain-linked daily return of Taiwan + Schwab (NT$), oldest first.

    Schwab is carried forward from its latest snapshot on or before each day.
    The day Schwab first appears its value counts as a deposit, not a gain, so
    adding the account never shows up as a jump in return. Deposits inside
    either account are still unknown and look like returns (same as before).
    """
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Taipei")
    snaps = sorted(((datetime.fromisoformat(s["valuedAt"]).astimezone(tz).date().isoformat(), s["totalValue"])
                    for s in schwab_snapshots), key=lambda x: x[0])
    out: list[dict[str, Any]] = []
    index, prev_total, prev_schwab, i, schwab_usd = 1.0, None, None, 0, None
    for row in taiwan_rows:
        while i < len(snaps) and snaps[i][0] <= row["date"]:
            schwab_usd = snaps[i][1]
            i += 1
        schwab_twd = schwab_usd * usd_twd if schwab_usd is not None else None
        total = row["totalAssets"] + (schwab_twd or 0.0)
        if prev_total:
            flow = schwab_twd if (schwab_twd is not None and prev_schwab is None) else 0.0
            index *= (total - flow) / prev_total
        prev_total, prev_schwab = total, schwab_twd
        out.append({"date": row["date"], "returnPercent": round((index - 1) * 100, 4)})
    return out


def add_schwab_to_daily_rows(taiwan_rows: list[dict[str, Any]], schwab_snapshots: list[dict[str, Any]],
                             usd_twd: float) -> list[dict[str, Any]]:
    """Copy of the daily rows where totalAssets = Taiwan + Schwab (carried forward, NT$)."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Taipei")
    snaps = sorted((datetime.fromisoformat(s["valuedAt"]).astimezone(tz).date().isoformat(), s["totalValue"])
                   for s in schwab_snapshots)
    out, i, schwab_usd = [], 0, None
    for row in taiwan_rows:
        while i < len(snaps) and snaps[i][0] <= row["date"]:
            schwab_usd = snaps[i][1]
            i += 1
        schwab_twd = round(schwab_usd * usd_twd, 2) if schwab_usd is not None else None
        out.append({**row, "taiwanAssets": row["totalAssets"], "schwabAssets": schwab_twd,
                    "totalAssets": round(row["totalAssets"] + (schwab_twd or 0.0), 2)})
    return out

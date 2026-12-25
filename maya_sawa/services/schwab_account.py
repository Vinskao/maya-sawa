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



def merge_cash_into_portfolio(portfolio: dict[str, Any], snapshot: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Cash outside every broker (NT$, entered by hand): its own region. It stays until a new amount is entered."""
    if not snapshot or not snapshot.get("totalValue"):
        return portfolio
    amount = round(snapshot["totalValue"], 2)
    formulas = portfolio.setdefault("summaryFormulas", {})
    for key in ("totalAssetsEstimated", "cashBalance"):
        if portfolio.get(key) is not None:
            portfolio[key] = round(portfolio[key] + amount, 2)
        if formulas.get(key):
            formulas[key] = f"{formulas[key]} + Cash {int(amount):,}"
    regions = portfolio.setdefault("regions", {})
    regions["cash"] = {"cash": amount, "totalAssets": amount, "totalPnl": None, "leverage": None}
    if "total" in regions:
        regions["total"] = {**regions["total"], "cash": portfolio.get("cashBalance"),
                            "totalAssets": portfolio.get("totalAssetsEstimated")}
    portfolio["offExchangeCash"] = {"valuedAt": snapshot["valuedAt"], "twd": amount}
    return portfolio

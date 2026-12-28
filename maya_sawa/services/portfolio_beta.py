"""How much market exposure the futures shorts take away: Sinopac and IBKR together, against the TAIEX (docs/PORTFOLIO_BETA.md).

Beta of a holding = slope of its daily returns on the TAIEX's over the stored year of bars. A stock future uses its
underlying share. A TAIEX future moves with the index, so its beta is 1. Private: it travels only inside /market/portfolio.
"""
from __future__ import annotations

from bisect import bisect_left
from typing import Any

INDEX_KEY = ("TW", "TAIEX")
TAIEX_FUTURES = ("TXF", "MXF", "TMF")
SESSIONS = 240          # about a year
MIN_RETURNS = 60        # fewer than this says more about a few days than about the stock
AFTER_TAIPEI = {"US"}   # New York closes after Taipei: Taipei's day meets the New York close before it


def _closes(stored: dict | None) -> dict[str, float]:
    return {bar["date"]: float(bar["close"]) for bar in (stored or {}).get("bars") or [] if bar.get("close")}


def beta(closes: dict[str, float], index: dict[str, float], market: str = "TW") -> float | None:
    """Slope on the index over days both have; None when the overlap is too short."""
    days = sorted(index)[-(SESSIONS + 1):]
    if market in AFTER_TAIPEI:
        own = sorted(closes)
        pairs = [(index[day], closes[own[at - 1]]) for day in days if (at := bisect_left(own, day))]
    else:
        pairs = [(index[day], closes[day]) for day in days if day in closes]
    moves = [(b[0] / a[0] - 1, b[1] / a[1] - 1) for a, b in zip(pairs, pairs[1:])]
    if len(moves) < MIN_RETURNS:
        return None
    mean_x, mean_y = (sum(column) / len(moves) for column in zip(*moves))
    spread = sum((x - mean_x) ** 2 for x, _ in moves)
    return sum((x - mean_x) * (y - mean_y) for x, y in moves) / spread if spread else None


def holdings(portfolio: dict[str, Any]) -> list[dict[str, Any]]:
    """Every Sinopac and IBKR position as {account, name, key, value}: value is signed NT$, key names its price series."""
    from ..databases.market_dashboard_db import market_for_currency
    rows = []
    for item in portfolio.get("positions") or []:
        code, key = str(item.get("code") or "").upper(), None
        if item.get("productType") == "futures":
            if code[:3] in TAIEX_FUTURES and item.get("pointValue"):
                key = INDEX_KEY
            elif item.get("contractSizeShares") and item.get("underlyingCode"):
                key = ("TW", str(item["underlyingCode"]))
        else:
            key = ("TW", code)
        value = abs(float(item.get("allocationValue") or 0))
        rows.append({"account": "taiwan", "name": item.get("name") or code, "key": key,
                     "value": -value if str(item.get("direction")).lower() == "sell" else value})
    for item in (portfolio.get("ibkr") or {}).get("positions") or []:
        code = str(item.get("code") or "").upper()
        stock = str(item.get("assetClass") or "").upper() == "STK"
        rows.append({"account": "ibkr", "name": item.get("name") or code, "value": float(item.get("marketValueTwd") or 0),
                     "key": (market_for_currency(item.get("currency")), code) if stock else None})
    return [row for row in rows if row["value"]]


def summarize(portfolio: dict[str, Any], read) -> dict[str, Any] | None:
    """`read` is PriceFallback.read. None when there is nothing to measure or no index history."""
    rows = holdings(portfolio)
    stored = read(sorted({INDEX_KEY, *(row["key"] for row in rows if row["key"])}))
    index = _closes(stored.get(INDEX_KEY))
    taiwan = ((portfolio.get("regions") or {}).get("taiwan") or {}).get("totalAssets")
    ibkr = ((portfolio.get("ibkr") or {}).get("twd") or {}).get("netLiquidation")
    equity = {"taiwan": taiwan or 0.0, "ibkr": ibkr or 0.0}
    if not rows or len(index) <= MIN_RETURNS or taiwan is None or sum(equity.values()) <= 0:
        return None
    long, short, missing = {"taiwan": 0.0, "ibkr": 0.0}, {"taiwan": 0.0, "ibkr": 0.0}, []
    betas: dict[tuple[str, str], float | None] = {INDEX_KEY: 1.0}
    for row in rows:
        key = row["key"]
        if key and key not in betas:
            betas[key] = beta(_closes(stored.get(key)), index, key[0])
        slope = betas.get(key) if key else None
        if slope is None:
            missing.append(row["name"])
            continue
        (short if row["value"] < 0 else long)[row["account"]] += slope * row["value"]

    def part(accounts) -> dict[str, Any]:
        assets, up, down = (sum(source[name] for name in accounts) for source in (equity, long, short))
        return {"before": round(up / assets, 2) if assets > 0 else None,
                "after": round((up + down) / assets, 2) if assets > 0 else None,
                "hedgedPercent": (round(-down / up * 100, 1) or 0.0) if up > 0 else None,
                "longExposure": round(up), "shortExposure": round(down), "netExposure": round(up + down)}

    return {**part(("taiwan", "ibkr")), "accounts": {"taiwan": part(("taiwan",)), "ibkr": part(("ibkr",)) if ibkr else None},
            "missing": missing, "indexDate": max(index), "sessions": min(len(index) - 1, SESSIONS),
            "ibkrFetchedAt": (portfolio.get("ibkr") or {}).get("fetchedAt")}


def attach(portfolio: dict[str, Any], read=None) -> dict[str, Any]:
    """Set `beta` on the merged portfolio."""
    if read is None:
        from .price_fallback import get_price_fallback
        read = get_price_fallback().read
    portfolio["beta"] = summarize(portfolio, read)
    return portfolio

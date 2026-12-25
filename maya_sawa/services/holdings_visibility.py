"""Who sees which of the founder's holdings (docs/PUBLIC_API.md, 2026-12-25).

Without signing in: the three largest. Signed in, or a routine with the agent key: all of them. The names are cut here, on the
server, so nothing has to be hidden on a page. Data about any single stock stays public; only "the founder holds it" does not.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

VISITOR_HOLDINGS = 3


def instrument(item: dict[str, Any]) -> tuple[str, str]:
    """What the position is about: a stock and the future on it are one holding."""
    return str(item.get("market") or "TW").upper(), str(item.get("underlyingCode") or item.get("code") or "").upper()


def largest(positions: list[dict[str, Any]], limit: int = VISITOR_HOLDINGS) -> set[tuple[str, str]]:
    """The first `limit` instruments of a list that is stored largest first (public_selection_from_portfolio)."""
    found: list[tuple[str, str]] = []
    for item in positions:
        if instrument(item) not in found:
            found.append(instrument(item))
    return set(found[:limit])


async def sees_all_holdings(request: Request) -> bool:
    """True for a signed-in account or the routines' agent key. Never refuses: a bad token is treated as a visitor."""
    from ..api.market import _verify_agent_key
    from ..core.auth.keycloak import get_bearer_token, require_authenticated
    try:
        _verify_agent_key(request)
        return True
    except HTTPException:
        pass
    if not get_bearer_token(request):
        return False
    try:
        await require_authenticated(request)
        return True
    except HTTPException:
        return False


def visitor_dashboard(board: dict[str, Any]) -> dict[str, Any]:
    positions = board["automatic"]["positions"]
    shown = largest(positions)
    kept = [item for item in positions if instrument(item) in shown]
    return {**board, "automatic": {**board["automatic"], "positions": kept,
                                   "more": len({instrument(item) for item in positions}) - len(shown)}}


def visitor_brief(brief: dict[str, Any]) -> dict[str, Any]:
    def key(item):  # how `stocks` (2330) and `overseas` (6857-JP) are keyed
        return item.get("spotCode") or f"{item.get('code')}-{item.get('market') or 'TW'}"
    held = list(dict.fromkeys(key(item) for item in brief["instruments"] if item["group"] == "automatic"))
    hidden = set(held[VISITOR_HOLDINGS:])
    # A hidden holding that is also on the watch list stays there, without a word that the founder holds it.
    gone = hidden - {key(item) for item in brief["instruments"] if item["group"] != "automatic"}
    unlabelled = lambda row: {**row, "via": [v for v in row.get("via", []) if v["group"] != "automatic"]}
    return {**brief, "more": len(hidden),
            "instruments": [item for item in brief["instruments"] if item["group"] != "automatic" or key(item) not in hidden],
            "stocks": {code: unlabelled(row) if code in hidden else row for code, row in brief["stocks"].items() if code not in gone},
            "overseas": {code: row for code, row in brief["overseas"].items() if code not in gone},
            "collecting": {kind: [code for code in codes if code not in gone] for kind, codes in brief["collecting"].items()}}


def writer_numbers(brief: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{analysis code: the same figures} for the daily draft's writer, who reads without a key: nothing says what is held."""
    return {code: {k: v for k, v in row.items() if k not in ("via", "group")}
            for code, row in {**brief["stocks"], **brief["overseas"]}.items()}


def visitor_monitor(monitor: dict[str, Any], positions: list[dict[str, Any]]) -> dict[str, Any]:
    from .benchmark_strength import holding_identity
    shown = largest(positions)
    codes = {holding_identity({"market": market, "code": code}) for market, code in shown}
    keep = lambda rows: [row for row in rows if row.get("code") in codes]
    return {**monitor, "holdings": keep(monitor["holdings"]),
            "nodes": [{**node, "configuration": {**node["configuration"], "holdings": keep(node["configuration"]["holdings"])}}
                      for node in monitor["nodes"]]}

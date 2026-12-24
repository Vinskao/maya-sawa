"""Which researcher is in charge of an AI analysis (docs/ANALYSIS_RESEARCHERS.md).

The kind of analysis decides: `analysisOwners` in config/market-presenters.json, with exceptions written as "kind:CODE".
Only versions the scheduled routine wrote since the division began carry a name: older ones were written without it, and a
text the site owner typed is the owner's own.
"""
from datetime import datetime, timezone

from .market_presenters import ANALYSIS_OWNERS, ANALYSIS_OWNERS_FROM as OWNERS_FROM, PRESENTERS

ROUTINE_EDITOR = 'agent:'  # updated_by of everything a scheduled agent saves


def owner_of(kind: str, code: str) -> str | None:
    return ANALYSIS_OWNERS.get(f'{kind}:{code.upper()}') or ANALYSIS_OWNERS.get(kind)


def researcher_of(kind: str, code: str, updated_at: datetime, editor: str | None) -> dict | None:
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    who = owner_of(kind, code)
    if not who or updated_at < OWNERS_FROM or not (editor or '').startswith(ROUTINE_EDITOR):
        return None
    return {key: PRESENTERS[who][key] for key in ('id', 'name', 'role')}

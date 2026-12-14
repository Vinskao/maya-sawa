"""Chat welcome and idle-reminder lines: edited in the sheet (tab greetings), read by the website.

core/data/greetings.json ([name, kind, chinese, english] rows) is used until the sheet has sent its rows.
"""
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.auth.keycloak import require_sheet_editor

router = APIRouter()
DEFAULTS = Path(__file__).parents[1] / "core" / "data" / "greetings.json"
FIELDS = ("name", "kind", "chinese", "english")
KINDS = ("welcome", "saucy")
_db = None


def _database():
    global _db
    if _db is None:
        from ..databases.greeting_db import GreetingDatabase
        from ..databases.market_dashboard_db import market_dashboard_db
        _db = GreetingDatabase(market_dashboard_db.engine)
    return _db


@lru_cache(maxsize=1)
def _file() -> tuple[dict[str, str], ...]:
    return tuple(dict(zip(FIELDS, row)) for row in json.loads(DEFAULTS.read_text(encoding="utf-8")))


class GreetingsBody(BaseModel):
    items: List[Dict[str, Any]]


# Plain def: FastAPI runs these database reads in its thread pool.
@router.get("/greetings/names")
def names() -> dict:
    stored = _database().names()
    return {"names": stored or list(dict.fromkeys(r["name"] for r in _file() if r["kind"] == "welcome"))}


@router.get("/greetings/all")
def everything(claims: Dict[str, Any] = Depends(require_sheet_editor)) -> dict:
    """What the chat uses now, for filling an empty sheet tab."""
    return {"items": _database().read() or list(_file())}


@router.get("/greetings")
def lines(name: str, language: Literal["chinese", "english"] = "chinese") -> dict:
    database = _database()
    rows = database.read(name) if database.names() else [r for r in _file() if r["name"] == name]
    return {kind: [r[language] for r in rows if r["kind"] == kind and r[language]] for kind in KINDS}


@router.put("/greetings")
def save(body: GreetingsBody, claims: Dict[str, Any] = Depends(require_sheet_editor)) -> dict:
    """Replaces the stored lines with the sheet's rows."""
    accepted, rejected = [], []
    for number, item in enumerate(body.items, start=2):
        row = {field: str(item.get(field) or "").strip() for field in FIELDS}
        if not any(row.values()):
            continue
        if not row["name"] or row["kind"] not in KINDS or not (row["chinese"] or row["english"]):
            rejected.append(f"row {number}: needs name, kind welcome/saucy and a line")
            continue
        accepted.append(row)
    if not any(row["kind"] == "welcome" for row in accepted):
        raise HTTPException(status_code=422, detail="No welcome lines; keeping the stored ones")
    _database().replace(accepted)
    return {"saved": len(accepted), "rejected": rejected}

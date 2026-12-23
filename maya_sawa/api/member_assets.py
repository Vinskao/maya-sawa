"""Everybody's own assets (docs/MEMBER_ASSETS.md): the website's endpoints and the connection for a member's own AI.

Who is asking comes from the verified sign-in only. The founder's assets come from the brokers and are shown on the
home page, so that account has nothing here. The AI connection can propose, never read or save.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from ..core.auth.keycloak import get_bearer_token, require_member_request, verify_resource_bearer_token
from ..core.config.config import Config
from ..databases.member_assets_db import Changed, TooMany
from ..services.member_assets import clean_rows, compare, get_member_assets_db, price_keys, read_text, value, version_of
from .mcp_core import McpServer, Tool

router = APIRouter(prefix="/market/my-assets", tags=["Member assets"])
SCOPE = "assets.propose"
PAGE = "https://tymultiverse.cc/my-assets"


def get_db():
    return get_member_assets_db()


def read_prices(keys):
    from ..services.price_fallback import get_price_fallback
    return get_price_fallback().read(keys)


async def viewer(request: Request) -> dict:
    claims = await require_member_request(request)
    if not claims.get("sub"):
        raise HTTPException(401, "Sign-in without an account number")
    return {"subject": claims["sub"], "founder": Config.GIT_COMMIT_REQUIRED_ROLE in claims.get("_roles", [])}


async def member(who: dict = Depends(viewer)) -> str:
    if who["founder"]:
        raise HTTPException(403, "The founder's assets come from the brokers")
    return who["subject"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Row(Body):
    account: str = Field(default="", max_length=40, description="A name for the account, such as 永豐 or IBKR. Never an account number.")
    market: Literal["TW", "US", "JP", "KR", "HK", "CASH", "OTHER"] = Field(description="CASH for cash balances, OTHER for things without a listed price")
    code: str = Field(default="", max_length=40, description="Ticker such as 2330 or AAPL; for CASH the currency code such as TWD")
    name: str = Field(default="", max_length=80)
    quantity: float = Field(description="Shares (one Taiwan lot 張 is 1000 shares), or the amount for CASH")
    cost: float | None = Field(default=None, description="Average cost of one share in the market's currency; omit when unknown")
    currency: str = Field(default="", max_length=8)
    price: float | None = Field(default=None, description="Only for OTHER: the current value of one unit")


class Preview(Body):
    text: str | None = Field(default=None, max_length=60000)
    rows: list[Row] | None = Field(default=None, max_length=200)
    mode: Literal["merge", "replace"] = "merge"


class Save(Body):
    rows: list[Row] = Field(min_length=1, max_length=200)
    mode: Literal["merge", "replace"] = "merge"
    version: str = Field(max_length=32)


class Confirm(Body):
    version: str = Field(max_length=32)


@router.get("")
def read(response: Response, who: dict = Depends(viewer), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    if who["founder"]:
        return {"founder": True}
    holdings = db.holdings(who["subject"])
    waiting = [{"id": item["id"], "createdAt": item["createdAt"], "mode": item["mode"], "count": len(item["rows"]),
                "changes": compare(holdings, item["rows"], item["mode"])} for item in db.proposals(who["subject"])]
    return {"founder": False, "version": version_of(holdings), **value(holdings, read_prices(price_keys(holdings))),
            "history": db.days(who["subject"]), "proposals": waiting, "aiAddress": Config.MEMBER_ASSETS_MCP_URL or None}


@router.post("/preview")
def preview(body: Preview, subject: str = Depends(member), db=Depends(get_db)):
    raw, errors = read_text(body.text) if body.text is not None else ([row.model_dump() for row in body.rows or []], [])
    rows, wrong = clean_rows(raw)
    current = db.holdings(subject)
    return {"rows": rows, "errors": errors + wrong, "changes": compare(current, rows, body.mode), "version": version_of(current)}


def _plan(rows, mode, version):
    def plan(current):
        if version_of(current) != version:
            raise Changed()
        changes = compare(current, rows, mode)
        if len(current) + len(changes["added"]) - len(changes["removed"]) > 200:
            raise TooMany()
        return changes["added"] + [item["after"] for item in changes["changed"]], [row["id"] for row in changes["removed"]]
    return plan


def _apply(db, subject, rows, mode, version, proposal=None):
    try:
        db.apply(subject, _plan(rows, mode, version), proposal)
    except Changed as exc:
        raise HTTPException(409, "Your holdings changed meanwhile; look at the preview again") from exc
    except TooMany as exc:
        raise HTTPException(422, "At most 200 holdings") from exc
    return {"saved": len(rows)}


@router.put("/holdings")
def save(body: Save, subject: str = Depends(member), db=Depends(get_db)):
    rows, errors = clean_rows([row.model_dump() for row in body.rows])
    if errors:
        raise HTTPException(422, "Some rows cannot be saved")
    return _apply(db, subject, rows, body.mode, body.version)


@router.delete("/holdings/{holding}")
def remove(holding: str, subject: str = Depends(member), db=Depends(get_db)):
    if not db.remove(subject, holding):
        raise HTTPException(404, "Not found")
    return {"deleted": True}


@router.delete("")
def erase(subject: str = Depends(member), db=Depends(get_db)):
    db.erase(subject)
    return {"deleted": True}


@router.post("/proposals/{proposal}/confirm")
def confirm(proposal: str, body: Confirm, subject: str = Depends(member), db=Depends(get_db)):
    found = next((item for item in db.proposals(subject) if item["id"] == proposal), None)
    if not found:
        raise HTTPException(404, "Not found")
    return _apply(db, subject, found["rows"], found["mode"], body.version, proposal)


@router.delete("/proposals/{proposal}")
def discard(proposal: str, subject: str = Depends(member), db=Depends(get_db)):
    if not db.discard(subject, proposal):
        raise HTTPException(404, "Not found")
    return {"deleted": True}


# ---- The member's own AI ----

def _metadata_url() -> str:
    return Config.MEMBER_ASSETS_MCP_URL.removesuffix("/mcp") + "/.well-known/oauth-protected-resource"


async def assistant(request: Request) -> str:
    if not Config.MEMBER_ASSETS_MCP_URL:
        raise HTTPException(404, "Not available")
    challenge = {"WWW-Authenticate": f'Bearer resource_metadata="{_metadata_url()}", scope="{SCOPE}"'}
    token = get_bearer_token(request)
    if not token:
        raise HTTPException(401, "Sign-in required", headers=challenge)
    try:
        claims = verify_resource_bearer_token(token, Config.MEMBER_ASSETS_MCP_URL)
    except HTTPException as exc:
        raise HTTPException(401, "Sign-in required", headers=challenge) from exc
    if SCOPE not in str(claims.get("scope", "")).split():
        raise HTTPException(403, "Asset scope required", headers=challenge)
    return claims["sub"]


@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
async def metadata():
    if not Config.MEMBER_ASSETS_MCP_URL:
        raise HTTPException(404, "Not available")
    return {"resource": Config.MEMBER_ASSETS_MCP_URL, "scopes_supported": [SCOPE], "bearer_methods_supported": ["header"],
            "authorization_servers": [Config.KEYCLOAK_AUTH_SERVER_URL.rstrip("/") + "/realms/" + Config.KEYCLOAK_REALM]}


class Proposal(Body):
    rows: list[Row] = Field(min_length=1, max_length=200)
    mode: Literal["merge", "replace"] = Field(default="merge", description="merge updates only the listed holdings; replace also removes "
                                              "holdings of the listed accounts that are not in rows, so use it only for a complete statement")


def propose(db, subject: str, asked: Proposal) -> dict:
    rows, errors = clean_rows([row.model_dump() for row in asked.rows])
    if errors:
        return {"status": "invalid", "errors": errors, "message": "Nothing was stored. Correct these rows and send all rows again."}
    try:
        db.propose(subject, asked.mode, rows)
    except TooMany:
        return {"status": "waiting", "message": f"Five proposals are already waiting. Ask the user to review them at {PAGE}"}
    changes = compare(db.holdings(subject), rows, asked.mode)
    return {"status": "waiting_for_confirmation", "message": f"Nothing is saved until the user confirms at {PAGE}",
            "added": len(changes["added"]), "changed": len(changes["changed"]), "removed": len(changes["removed"]), "same": changes["same"]}


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request, subject: str = Depends(assistant), db=Depends(get_db)):
    return await McpServer("TY Multiverse my assets", "1.0.0", [Tool(
        name="propose_holdings", read_only=False, model=Proposal, handler=lambda asked: propose(db, subject, asked),
        description="Send the signed-in user's own holdings, read from what they gave you, to their asset page. They are stored only after "
                    "the user confirms them there. Copy numbers exactly; leave out what you cannot read, and never send account numbers or passwords.",
        usage="Send rows with market, code, quantity and, when known, cost.", unavailable="The asset page is temporarily unavailable; nothing was stored.",
    )], max_body=120000).handle(request)


@router.get("/mcp", include_in_schema=False, dependencies=[Depends(assistant)])
async def no_stream():
    return Response(status_code=405, headers={"Allow": "POST"})

"""LINE Official Account: the webhook LINE calls, and an owner-only look at the state and the next digest."""
import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request

from ..core.auth.keycloak import require_manage_users_request
from ..services.line import digest, invite, runner
from ..services.line.client import LineClient, LineRefused, LineUnknown, signed

router = APIRouter(prefix="/line", tags=["LINE"])


@router.post("/webhook", include_in_schema=False)
async def webhook(request: Request, work: BackgroundTasks, x_line_signature: str | None = Header(None)):
    """Only bodies signed with the channel secret. LINE wants a quick 200, so the replies are sent afterwards."""
    keys = runner.credentials()
    if not keys:
        raise HTTPException(404, "Not found")
    body = await request.body()
    if not signed(keys[1], body, x_line_signature):
        raise HTTPException(401, "Bad signature")
    try:
        events = json.loads(body).get("events") or []
    except (ValueError, AttributeError):
        raise HTTPException(400, "Bad body") from None
    if events:
        work.add_task(runner.handle, events)
    return {"ok": True}


def _status() -> dict:
    keys, now = runner.credentials(), datetime.now(timezone.utc)
    material, state = runner.load(), runner._state()
    sent = set(json.loads(state.get(runner.SENT_COMPARISONS) or "[]"))
    preview = digest.build(digest.pick_stocks(material["stocks"], now), digest.pick_comparison(material["comparisons"], sent, now),
                           material["macro"], now.astimezone(runner.TAIPEI))
    today = runner.todays()
    found = {"configured": bool(keys), "lastWeek": state.get(runner.WEEK_KEY), "lastDay": state.get(runner.DAY_KEY), "preview": preview,
             "invitation": invite.message(today) if invite.enabled() and today and today["seconds"] else None}
    if keys:
        client = LineClient(keys[0])
        try:
            account, local = client.info(), now.astimezone(runner.TAIPEI)
            friends, left = runner.friends_of(client, local), client.remaining()
            days = invite.plan(local.date(), friends, left) if invite.enabled() and friends is not None else (runner.SEND_WEEKDAY,)
            if found["invitation"]:
                found["invitationProblem"] = client.problem([found["invitation"]])
            found |= {"basicId": account.get("basicId"), "name": account.get("displayName"), "friends": friends, "remaining": left,
                      "sendingOn": ["一二三四五六日"[day] for day in days], "webhook": client.webhook()}
        except (LineRefused, LineUnknown) as exc:
            found["error"] = str(exc)
    return found


@router.get("/status", include_in_schema=False)
async def status(user=Depends(require_manage_users_request)):
    return await asyncio.to_thread(_status)

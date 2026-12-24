"""One daily reading as a seminar invitation: its data, the list of days and the pictures (docs/INVITATIONS.md). Public, read-only."""
import asyncio
import logging
from datetime import date

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..core.public_api import public_data
from ..services import invitation

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/market", tags=["invitations"])
GROUP = "每日精讀"


async def _read(day: str) -> dict:
    try:
        date.fromisoformat(day if day != "latest" else "2026-12-24")
    except ValueError:
        raise HTTPException(status_code=404, detail="No such day") from None
    try:
        found = await asyncio.to_thread(invitation.latest) if day == "latest" else await asyncio.to_thread(invitation.read, day)
    except Exception as exc:
        logger.exception("Invitation read failed")
        raise HTTPException(status_code=503, detail="Invitations unavailable") from exc
    if not found:
        raise HTTPException(status_code=404, detail="No reading that day")
    return found


@router.get("/invitations", **public_data("每日市場精讀分享會清單：日期、標題與當天的講者", GROUP))
async def list_invitations():
    try:
        return {"items": await asyncio.to_thread(invitation.recent)}
    except Exception as exc:
        logger.exception("Invitation list failed")
        raise HTTPException(status_code=503, detail="Invitations unavailable") from exc


@router.get("/invitations/{day}", **public_data("單日精讀：講者、各段時間、文字版與語音網址（latest 為最新一集）", GROUP))
async def get_invitation(day: str):
    return await _read(day)


@router.get("/publishing/invitations/{day}/{shape}.png", include_in_schema=False)
async def invitation_picture(day: str, shape: str):
    """`post` for the social posts, `preview` for shared links, `line` for the LINE message."""
    from ..services.social import invitation_promo
    if shape not in invitation_promo.SIZES or day == "latest":
        raise HTTPException(status_code=404, detail="No such picture")
    found = await _read(day)
    image = await asyncio.to_thread(invitation_promo.render, found, shape)
    # Without a recording there are no times yet: that picture is replaced a minute later.
    return Response(image, media_type="image/png", headers={"Cache-Control": f"public, max-age={86400 if found['seconds'] else 300}"})

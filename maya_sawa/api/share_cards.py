"""Data cards that can be shared: the list, one issue, and its pictures (docs/SHARE_CARDS.md). Public and read-only."""
import asyncio
import logging
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..core.public_api import public_data
from ..databases.share_card_db import share_card_db as database
from ..services.share_cards import BY_ID, ISSUE, KINDS

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/market", tags=["share-cards"])
GROUP = "資料卡"


async def _read(kind: str, issue: str) -> dict:
    if kind not in BY_ID or not (issue == "latest" or re.fullmatch(ISSUE, issue)):
        raise HTTPException(status_code=404, detail="No such card")
    try:
        found = await asyncio.to_thread(lambda: database().read(kind, issue))
    except Exception as exc:
        logger.exception("Share card read failed")
        raise HTTPException(status_code=503, detail="Share cards unavailable") from exc
    if not found:
        raise HTTPException(status_code=404, detail="No such card")
    return found


@router.get("/share-cards", **public_data("可分享的資料卡清單，含每一種最新一期", GROUP))
async def list_share_cards():
    """Every kind that has an issue: its title, who made it and the newest issues, in the site's order."""
    def read():
        found = {card["kind"]: card for card in database().latest()}
        return [{"kind": kind.id, "researcher": kind.researcher, "title": found[kind.id]["title"], "lead": found[kind.id]["lead"], "dated": found[kind.id]["dated"], "more": kind.more,
                 "issues": database().issues(kind.id)} for kind in KINDS if kind.id in found]
    try:
        return {"kinds": await asyncio.to_thread(read)}
    except Exception as exc:
        logger.exception("Share card list failed")
        raise HTTPException(status_code=503, detail="Share cards unavailable") from exc


@router.get("/share-cards/{kind}/{issue}", **public_data("單一期資料卡（latest 為最新一期）", GROUP))
async def get_share_card(kind: str, issue: str):
    """One issue as it was made; it never changes afterwards."""
    return {key: value for key, value in (await _read(kind, issue)).items() if key not in ("post", "revision")}


@router.get("/publishing/share-cards/{kind}/{issue}/{shape}.png", include_in_schema=False)
async def share_card_picture(kind: str, issue: str, shape: str):
    """`post` for the social posts, `preview` for shared links."""
    from ..services.social import card_promo
    if shape not in card_promo.SIZES:
        raise HTTPException(status_code=404, detail="No such picture")
    image = await asyncio.to_thread(card_promo.render, await _read(kind, issue), shape)
    return Response(image, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

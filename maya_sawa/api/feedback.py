"""Feedback after a report, a recording or a video (docs/FEEDBACK.md): the frontend server writes, the Palais reads.

The browser posts to the frontend's own /api/market/feedback; only that server holds the internal secret.
"""
import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.auth.internal import require_internal_secret
from ..core.auth.keycloak import require_palais_reader
from ..databases.feedback_db import ANSWERS, CHANNELS, KINDS, REASONS, TARGET_PATTERN, VISITOR_PATTERN, feedback_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/market", tags=["feedback"])


class FeedbackReport(BaseModel):
    visitor: str = Field(pattern=VISITOR_PATTERN)
    channel: Literal[CHANNELS]  # type: ignore[valid-type]
    kind: Literal[KINDS]  # type: ignore[valid-type]
    target: str = Field(pattern=TARGET_PATTERN)
    answer: Literal[ANSWERS] | None = None  # type: ignore[valid-type]
    reason: Literal[REASONS] | None = None  # type: ignore[valid-type]


@router.post("/internal/feedback", dependencies=[Depends(require_internal_secret)])
async def report_feedback(body: FeedbackReport):
    try:
        recorded = await asyncio.to_thread(feedback_db.record, body.visitor, body.channel, body.kind, body.target, body.answer, body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Feedback could not be recorded")
        raise HTTPException(status_code=503, detail="Feedback unavailable") from exc
    return {"recorded": recorded}


def _reads() -> dict:
    """How the last reading of likes went, by channel."""
    from ..databases.market_dashboard_db import market_dashboard_db
    from ..services.social import likes
    from ..services.social.outbox import SocialOutbox
    return likes.status(SocialOutbox(market_dashboard_db.engine))


@router.get("/admin/feedback")
async def feedback_view(days: int = Query(default=30, ge=1, le=365), _claims: dict = Depends(require_palais_reader)):
    try:
        found = await asyncio.to_thread(feedback_db.summary, days)
    except Exception as exc:
        logger.exception("Feedback read failed")
        raise HTTPException(status_code=503, detail="Feedback unavailable") from exc
    try:
        reads = await asyncio.to_thread(_reads)
    except Exception:
        logger.exception("How the likes were read is unknown")
        reads = {}
    channels = []   # every channel has a line: one without data is what the dashboard is for
    for channel in CHANNELS:
        mine = [group for group in found["groups"] if group["channel"] == channel]
        channels.append({"channel": channel, "shown": sum(group["shown"] for group in mine), "answered": sum(group["answered"] for group in mine),
                         "likes": sum(group["likes"] for group in mine), "lastAt": max((group["lastAt"] for group in mine if group["lastAt"]), default=None),
                         "read": reads.get(channel)})
    return {"days": days, "channels": channels, **found}

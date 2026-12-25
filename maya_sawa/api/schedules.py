"""Did every schedule run? For the owner's Palais (docs/SCHEDULE_BOARD.md)."""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException

from ..core.auth.keycloak import require_manage_users_request
from ..services.schedule_board import read_board

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/market", tags=["schedules"])


@router.get("/admin/schedules")
async def schedules(_claims: dict = Depends(require_manage_users_request)):
    try:
        return await asyncio.to_thread(read_board)
    except Exception as exc:
        logger.exception("Schedule board read failed")
        raise HTTPException(status_code=503, detail="Schedules unavailable") from exc

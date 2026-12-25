"""Schedules say here that they ran. It never raises: a schedule must not fail because its record did."""
import asyncio
import logging
import time
from datetime import datetime, timezone

from .schedules import from_title

logger = logging.getLogger(__name__)
QUIET_SECONDS = 600                       # a loop that runs every few seconds is written down every ten minutes
UNKNOWN = "unknown:"
_written: dict[str, tuple[bool, float]] = {}


def note(schedule: str, ok: bool = True, at: datetime | None = None) -> None:
    from ..databases.schedule_run_db import schedule_run_db
    try:
        schedule_run_db().record(schedule, ok, at or datetime.now(timezone.utc))
    except Exception as exc:
        logger.warning("Run of %s not recorded: %s", schedule, type(exc).__name__)


async def beat(schedule: str, ok: bool = True) -> None:
    """One round of a loop in this process ended."""
    before = _written.get(schedule)
    if before and before[0] == ok and time.monotonic() - before[1] < QUIET_SECONDS:
        return
    _written[schedule] = (ok, time.monotonic())
    await asyncio.to_thread(note, schedule, ok)


async def reported(label: str) -> None:
    """A cloud routine reported its token use, its last step. A label nobody registered is kept, so the board can say so."""
    known = from_title(label)
    await asyncio.to_thread(note, known.id if known else f"{UNKNOWN}{label.strip()[:80]}")


async def told(title: str) -> None:
    """A cloud routine sent a notification; unlike usage, other senders use this too, so an unknown title is not a schedule."""
    known = from_title(title)
    if known:
        await asyncio.to_thread(note, known.id)

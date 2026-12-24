"""One message an evening about the work the routines finished, instead of one per routine (docs/TELEGRAM_NOTIFY.md)."""
import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

logger = logging.getLogger(__name__)
TAIPEI = timezone(timedelta(hours=8))
AT = time(22, 40)  # after the Taiwan evening run (21:15) and its catch-up check (22:30)
RUN = "notice-digest"
LONGEST_GAP = timedelta(days=7)
CHECK_EVERY = 600


def compose(rows: list[dict]) -> tuple[str, str]:
    """(title, body), oldest first. Reports with the same title share a line."""
    merged: dict[str, list[str]] = {}
    for row in rows:
        first = (row.get("body") or "").strip().split("\n")[0].strip()
        merged.setdefault(row["title"], []).append(first if len(first) <= 90 else first[:89] + "…")
    lines = []
    for title, details in merged.items():
        text = "；".join(dict.fromkeys(detail for detail in details if detail))
        lines.append(f"• {title}{f' ×{len(details)}' if len(details) > 1 else ''}{f'：{text}' if text else ''}")
    return f"今天完成 {len(rows)} 項", "\n".join(lines)


def run_once(now: datetime, store, history, send) -> bool:
    """Sends what was reported since the last digest. True when a digest went out."""
    local = now.astimezone(TAIPEI)
    if local.time() < AT:
        return False
    today, last = local.date(), store.last_fired().get(RUN)
    since = datetime.combine(last, AT, TAIPEI) if last else local - timedelta(days=1)
    if not store.record(RUN, today, ""):
        return False
    try:
        rows = history.recent(200, ("log",), max(since, local - LONGEST_GAP))[::-1]
        if not rows:
            return False
        if send("digest", *compose(rows)).get("sent"):
            return True
    except Exception:
        logger.exception("Evening digest failed")
    store.release(RUN, today)
    return False


async def loop():
    from . import telegram_notify
    from .market_automation import automation_store
    from ..databases.market_notification_db import market_notification_db
    while True:
        try:
            await asyncio.to_thread(run_once, datetime.now(timezone.utc), automation_store(), market_notification_db, telegram_notify.send)
        except Exception as exc:
            logger.warning("Evening digest check failed: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY)

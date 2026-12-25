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


def with_missed(title: str, body: str, missed: list[str]) -> tuple[str, str]:
    """What did not run comes first: that is what the owner can still do something about."""
    if not missed:
        return title, body
    return f"{title}，{len(missed)} 個排程沒跑好", f"⚠️ {'、'.join(missed)}" + (f"\n{body}" if body else "")


def run_once(now: datetime, store, history, send, missed=lambda: []) -> bool:
    """Sends what was reported since the last digest, and which schedules did not run. True when a digest went out."""
    local = now.astimezone(TAIPEI)
    if local.time() < AT:
        return False
    today, last = local.date(), store.last_fired().get(RUN)
    since = datetime.combine(last, AT, TAIPEI) if last else local - timedelta(days=1)
    if not store.record(RUN, today, ""):
        return False
    try:
        rows = history.recent(200, ("log",), max(since, local - LONGEST_GAP))[::-1]
        late = _missed(missed)
        if not rows and not late:
            return False
        if send("digest", *with_missed(*compose(rows), late)).get("sent"):
            return True
    except Exception:
        logger.exception("Evening digest failed")
    store.release(RUN, today)
    return False


def _missed(read) -> list[str]:
    try:
        return read()
    except Exception as exc:
        logger.warning("Schedules could not be checked for the digest: %s", type(exc).__name__)
        return []


async def loop():
    from . import telegram_notify
    from . import schedule_board
    from .market_automation import automation_store
    from .schedule_log import beat
    from ..databases.market_notification_db import market_notification_db
    while True:
        try:
            now = datetime.now(timezone.utc)
            await asyncio.to_thread(run_once, now, automation_store(), market_notification_db, telegram_notify.send,
                                    lambda: schedule_board.missed(schedule_board.read_board()))
            if now.astimezone(TAIPEI).time() >= AT:
                await beat("notice-digest")
        except Exception as exc:
            await beat("notice-digest", False)
            logger.warning("Evening digest check failed: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY)

"""Did foreign investors buy or sell big today? Market-wide cash-market net buying/selling from TWSE (BFI82U).

"Big" means at least 100億 and at least 1.5x the recent average daily net amount (200億 alone while there is too little
history). Used by the homepage, the Taiwan pre-market digest and the US pre-market message. docs/INSTITUTIONAL_TOTAL.md
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import chip_fallback
from .schedule_log import beat

logger = logging.getLogger(__name__)
TPE = ZoneInfo("Asia/Taipei")
URL = "https://www.twse.com.tw/rwd/zh/fund/BFI82U"
YI = 100_000_000
BIG_FLOOR_YI = 100          # a "big" day is at least this many 億
BIG_FLOOR_THIN_YI = 200     # ...or this many while fewer than MIN_PRIOR days are known
BIG_RATIO = 1.5             # ...and at least this multiple of the recent average
MIN_PRIOR = 5
WINDOW = 20
FLAT_YI = 1
RUN_AT = (17, 45)           # Taipei; the table is published after the close
REQUEST_GAP_SECONDS = 1.2
RETRY_WAIT_SECONDS = 20.0   # TWSE throttles bursts; one slower retry usually gets through
LEVEL_WORD = {"big-buy": "大買超", "big-sell": "大賣超", "buy": "買超", "sell": "賣超", "flat": "持平"}


def _amount(cell) -> int:
    return int(str(cell).replace(",", "").strip())


def parse_bfi82u(payload: dict) -> dict | None:
    """One trading day: net amounts in TWD, or None for a holiday / unpublished day."""
    if not isinstance(payload, dict) or payload.get("stat") != "OK" or not payload.get("data") or not payload.get("date"):
        return None
    nets = {str(row[0]).strip(): _amount(row[3]) for row in payload["data"] if len(row) >= 4}
    try:
        foreign = nets["外資及陸資(不含外資自營商)"] + nets.get("外資自營商", 0)
        dealer = nets["自營商(自行買賣)"] + nets["自營商(避險)"]
        trust, total = nets["投信"], nets["合計"]
    except (KeyError, ValueError):
        return None
    raw = str(payload["date"])
    return {"date": f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}", "foreign": foreign, "trust": trust, "dealer": dealer, "total": total}


def classify(points: list[dict]) -> dict | None:
    """points oldest -> newest. Level of the latest day's foreign net, its streak and its size against the recent average."""
    if not points:
        return None
    latest, prior = points[-1], points[:-1][-WINDOW:]
    yi = latest["foreign"] / YI
    average = sum(abs(p["foreign"]) for p in prior) / len(prior) / YI if prior else 0.0
    ratio = abs(yi) / average if average else None
    trust_average = sum(abs(p["trust"]) for p in prior) / len(prior) / YI if prior else 0.0
    trust_ratio = abs(latest["trust"]) / YI / trust_average if trust_average else None
    if abs(yi) < FLAT_YI:
        level = "flat"
    else:
        enough = len(prior) >= MIN_PRIOR
        big = (abs(yi) >= BIG_FLOOR_YI and ratio is not None and ratio >= BIG_RATIO) if enough else abs(yi) >= BIG_FLOOR_THIN_YI
        level = ("big-" if big else "") + ("buy" if yi > 0 else "sell")
    streak = 1 if level != "flat" else 0
    for earlier in reversed(points[:-1]):
        if streak and (earlier["foreign"] > 0) == (yi > 0) and earlier["foreign"] != 0:
            streak += 1
        else:
            break
    return {"date": latest["date"], "foreignYi": round(yi), "trustYi": round(latest["trust"] / YI),
            "dealerYi": round(latest["dealer"] / YI), "level": level, "streak": streak,
            "ratio": round(ratio, 1) if ratio is not None and len(prior) >= MIN_PRIOR else None, "priorDays": len(prior),
            "trustRatio": round(trust_ratio, 1) if trust_ratio is not None and len(prior) >= MIN_PRIOR else None}


def _side(amount_yi: int, name: str) -> str:
    return f"{name}{'買超' if amount_yi > 0 else '賣超' if amount_yi < 0 else '持平'}" + (f" {abs(amount_yi):,} 億元" if amount_yi else "")


def describe(points: list[dict]) -> tuple[str, str] | None:
    """(reading, spoken) for the latest day, or None without data."""
    c = classify(points)
    if not c:
        return None
    month, day = c["date"][5:7].lstrip("0"), c["date"][8:10].lstrip("0")
    word = LEVEL_WORD[c["level"]]
    head = f"外資現貨{word}" + (f" {abs(c['foreignYi']):,} 億元" if c["level"] != "flat" else "")
    notes = []
    if c["ratio"] is not None and c["level"] != "flat":
        notes.append(f"約為近 {min(WINDOW, c['priorDays'])} 日平均單日淨額的 {c['ratio']:.1f} 倍")
    if c["streak"] >= 2:
        notes.append(f"連續 {c['streak']} 日{'買超' if c['foreignYi'] > 0 else '賣超'}")
    first = f"外資現貨（{month}/{day}）{word}" + (f" {abs(c['foreignYi']):,} 億元" if c["level"] != "flat" else "")
    first += ("：" + "，".join(notes)) if notes else ""
    others = f"{_side(c['trustYi'], '投信')}，{_side(c['dealerYi'], '自營商')}。"
    reading = f"{first}。\n{others}"
    spoken = head + ("，" + "，".join(notes) if notes else "") + "。" + others
    return reading, spoken


def recent_points(today: date, days: int = 40) -> list[dict]:
    from ..databases.institutional_total_db import institutional_total_db
    return institutional_total_db.recent(today, days)


async def collect(client, db, today: date, days: int = 4, gap: float = REQUEST_GAP_SECONDS,
                  retry_wait: float = RETRY_WAIT_SECONDS, backup=chip_fallback.institutional_total) -> int:
    """Fetch trading days (weekdays) not stored yet, today back `days` calendar days. Returns the rows stored."""
    stored_days = await asyncio.to_thread(db.days, today - timedelta(days=days), today)
    stored = 0
    for offset in range(days + 1):
        day = today - timedelta(days=offset)
        if day.weekday() >= 5 or day.isoformat() in stored_days:
            continue
        row = None
        for attempt in range(2):
            try:
                response = await client.get(URL, params={"response": "json", "dayDate": day.strftime("%Y%m%d"), "type": "day"})
                response.raise_for_status()
                row = parse_bfi82u(response.json())
                break
            except Exception as exc:
                logger.warning("TWSE institutional total %s failed (try %d): %s", day, attempt + 1, type(exc).__name__)
                if attempt == 0:
                    await asyncio.sleep(retry_wait)
                    continue
                try:
                    row = await asyncio.to_thread(backup, day)
                except Exception as backup_error:
                    logger.warning("FinMind institutional total %s failed: %s", day, type(backup_error).__name__)
        if row:
            await asyncio.to_thread(db.upsert, row)
            stored += 1
        await asyncio.sleep(gap)
    return stored


def _seconds_to_next_run(now: datetime) -> float:
    run = now.replace(hour=RUN_AT[0], minute=RUN_AT[1], second=0, microsecond=0)
    if run <= now:
        run += timedelta(days=1)
    return (run - now).total_seconds()


class InstitutionalTotalCollector:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._backfilled = False

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        import httpx
        from ..databases.institutional_total_db import institutional_total_db
        await asyncio.sleep(120)
        while True:
            try:
                async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "Mozilla/5.0"}) as client:
                    stored = await collect(client, institutional_total_db, datetime.now(TPE).date(), days=45)
                self._backfilled = True
                logger.info("Institutional total: %d new days", stored)
                await beat("institutions")
            except Exception:
                await beat("institutions", False)
                logger.exception("Institutional total collection failed")
            await asyncio.sleep(_seconds_to_next_run(datetime.now(TPE)))


institutional_total_collector = InstitutionalTotalCollector()

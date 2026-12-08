"""Make sure a watched Taiwan stock's material filing reaches the owner (2026-12-08).

On 2026-12-07 穩懋 (3105) published self-reported earnings at 15:09. The 21:15 Taiwan run failed because maya-sawa was
down, and the 08:00 digest let Gemini fold the filing into theme lines, so it never reached the owner. Three guards:

1. ``pinned_section``: the digest lists material filings of watched names verbatim, before any AI summary.
2. ``fire_material_events``: a material filing fires a targeted Taiwan analysis at once (event mode), once per filing.
3. ``taiwan_catch_up``: if the evening run wrote nothing by 22:30, re-run it once; still nothing by 23:30, alert.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import market_automation

logger = logging.getLogger(__name__)
TPE = ZoneInfo("Asia/Taipei")

# Filings that can move a price: self-reported results (often published with a 注意交易 notice), results, revenue,
# investor conferences, clarifications of media reports, disposition, capital changes and acquisitions.
MATERIAL = re.compile(r"自結|財務|獲利|損益|營收|法說|澄清|處置|注意交易|減資|增資|收購|合併|私募")
PINNED_LIMIT = 8
CATCH_UP_AT = time(22, 30)
ALERT_AT = time(23, 30)
RUN_STARTS = time(21, 10)
EVENING_ENDS = timedelta(hours=6)  # a check after midnight still belongs to the previous evening


def is_material(item: dict) -> bool:
    return item.get("kind") == "公告" and bool(MATERIAL.search(f"{item.get('title', '')}{item.get('detail', '')}"))


_FIGURE = re.compile(r"(營業收入|歸屬母公司業主淨利|每股盈餘)\((百萬元|元)\)\s+([-\d,.]+)\s+[-\d,.]+\s+([+-]?[\d,.]+%)")
_LABEL = {"營業收入": "營收", "歸屬母公司業主淨利": "淨利", "每股盈餘": "EPS"}


def key_figures(raw: str | None) -> str | None:
    """The month's self-reported figures from a 注意交易 notice: section (1), current value and change on a year ago."""
    text = raw or ""
    start = text.find("(1)")
    if start < 0:
        return None
    block = text[start:text.find("(2)", start) if "(2)" in text[start:] else None]
    period = re.search(r"\d{3}年\d{1,2}月", block)
    parts = [f"{_LABEL[name]} {value}{' 百萬' if unit == '百萬元' else ''}（{change}）"
             for name, unit, value, change in _FIGURE.findall(block)]
    if not parts:
        return None
    return (f"{period.group(0)} " if period else "") + "、".join(parts)


def pinned_section(items: list[dict], names: dict[str, str] | None = None) -> str | None:
    material = sorted((i for i in items if is_material(i)), key=lambda i: i["published"], reverse=True)
    if not material:
        return None
    lines = ["📌 持股公告（原文）"]
    for item in material[:PINNED_LIMIT]:
        when = item["published"].astimezone(TPE)
        figures = key_figures(item.get("raw"))
        detail = f"｜{figures}" if figures else (f"｜{item['detail'][:90]}" if item.get("detail") else "")
        name = item.get('name') or (names or {}).get(item['code'], '')
        lines.append(f"{item['code']} {name} {when:%m/%d %H:%M} {item['title'][:70]}{detail}")
    if len(material) > PINNED_LIMIT:
        lines.append(f"另有 {len(material) - PINNED_LIMIT} 則")
    return "\n".join(lines)


def _filing_key(item: dict) -> str:
    raw = f"{item['code']}|{item['published'].isoformat()}|{item['title']}"
    return "disclosure:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


async def fire_material_events(store, items: list[dict], now: datetime | None = None) -> list[str]:
    """Fire one event-mode Taiwan run for the codes with new material filings; returns the codes fired."""
    claimed = [(item, key) for item in items if is_material(item)
               for key in [_filing_key(item)] if store.record(key, market_automation.EVENT_DAY, "")]
    if not claimed:
        return []
    codes = sorted({item["code"] for item, _ in claimed})
    titles = "；".join(f"{item['code']} {item['title'][:40]}" for item, _ in claimed[:4])
    result = await market_automation.fire_analysis_event(
        store, event_key="|".join(sorted(key for _, key in claimed)), codes=codes,
        reason=f"持股或觀察名單的重大訊息（{titles}）", now=now)
    if result.get("state") not in ("fired", "done"):
        for _, key in claimed:  # nothing ran: let the next pass try again
            store.release(key, market_automation.EVENT_DAY)
        return []
    return codes


async def taiwan_catch_up(store, now: datetime, last_write: datetime | None, send) -> str:
    """Re-run the evening Taiwan analysis once when it wrote nothing; alert when even that did not help."""
    local = now.astimezone(TPE)
    evening = (local - EVENING_ENDS).date()
    if evening.weekday() > 4:
        return "no-session"
    started = datetime.combine(evening, RUN_STARTS, TPE)
    if last_write is not None and last_write >= started:
        return "ok"
    if local < datetime.combine(evening, CATCH_UP_AT, TPE):
        return "waiting"
    run = market_automation.RUNS[0]
    if store.record("taiwan:catch-up", evening, ""):
        try:
            await market_automation.fire_routine(run, (
                f"補跑：{evening:%Y-%m-%d} 21:15 的台股收盤後分析沒有寫入任何標的（可能服務暫時中斷）。"
                "這是補跑，不做輪班檢查，照原本規則完整執行一次；本日已更新的標的沒有新資料就略過。"))
            return "fired"
        except Exception as exc:
            store.release("taiwan:catch-up", evening)
            logger.warning("Taiwan catch-up not fired: %s", type(exc).__name__)
    if local < datetime.combine(evening, ALERT_AT, TPE):
        return "waiting"
    if not store.record("taiwan:catch-up-alert", evening, ""):
        return "done"
    send("attention", "市場 AI 分析｜台股收盤後未完成",
         f"{evening:%m/%d} 21:15 的台股分析沒有寫入任何標的，22:30 補跑後仍沒有。請檢查 maya-sawa 與雲端排程。")
    return "alerted"


def last_taiwan_routine_write(engine) -> datetime | None:
    from sqlalchemy import text
    with engine.connect() as connection:
        return connection.execute(text(
            "select max(updated_at) from maya_sawa_market_ai_analysis_revision where model like '%台股收盤後%'")).scalar()


async def run_pass(codes: list[str], client) -> None:
    """One check from the MOPS loop: fire analyses for new material filings, then the evening catch-up."""
    from . import news_digest, telegram_notify
    from ..databases.market_dashboard_db import market_dashboard_db
    import asyncio

    store = market_automation.automation_store()
    now = datetime.now(TPE)
    watched = {c for c in codes if c.isdigit() and len(c) == 4}
    since = now - timedelta(days=1)
    items = []
    for url, parse in ((news_digest.TWSE_URL, news_digest.twse_announcements),
                       (news_digest.TPEX_URL, news_digest.tpex_announcements)):
        try:
            response = await client.get(url)
            response.raise_for_status()
            items += parse(response.json(), watched, since)
        except Exception:
            logger.warning("Announcement feed %s unavailable", url)
    if items:
        await fire_material_events(store, items, now)
    last = await asyncio.to_thread(last_taiwan_routine_write, market_dashboard_db.engine)
    await taiwan_catch_up(store, now, last, telegram_notify.send)

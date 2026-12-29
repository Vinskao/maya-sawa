"""Investor conferences (法說會) from MOPS, with each deck read into key points (docs/INVESTOR_CONFERENCES.md).

The events list (TDCC IR platform) only shows upcoming conferences, so once one is over nothing remembered what was
said. This collector keeps every conference of the followed Taiwan stocks and has Gemini read the deck PDF, so an
analysis or post can say "上次法說（10/30）講了什麼".
"""
from __future__ import annotations

import asyncio
import base64
import html as html_lib
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from . import gemini_budget
from .schedule_log import beat

logger = logging.getLogger(__name__)
TPE = ZoneInfo("Asia/Taipei")
MOPS_HISTORY = "https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1"
DECK_BASE = "https://mopsov.twse.com.tw/nas/STR/"
REQUEST_GAP_SECONDS = 1.5      # MOPS blocks bursts
DECKS_PER_RUN = 6
MAX_DECK_BYTES = 18 * 1024 * 1024  # Gemini inline limit is 20 MB
RUN_HOURS = (7, 19)            # Taipei

_ROW = re.compile(r"<tr[^>]*data-type='body'[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_DECK = re.compile(r"fileName\.value=\"([0-9A-Za-z_]+\.pdf)\"")
_SECRET = re.compile(r"[^。，；]*(https?://|網址|活動碼|會議碼|密碼|會議號|ID[:：]|Passcode|password)[^。；]*[。；，]?", re.I)
_RESULTS = re.compile(r"(第\s*[1-4一二三四]\s*季|Q[1-4]|上半年|全年|年度)(營運|財務|經營|業績)")


def _text(cell: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", cell)).split())


def roc_date(value: str) -> date | None:
    match = re.fullmatch(r"\s*(\d{2,3})/(\d{1,2})/(\d{1,2})\s*", value or "")
    if not match:
        return None
    try:
        return date(int(match[1]) + 1911, int(match[2]), int(match[3]))
    except ValueError:
        return None


def public_summary(text: str) -> str:
    """MOPS 擇要訊息 without meeting links, codes and passwords (they are for attendees, not for publishing)."""
    cleaned = _SECRET.sub("", text or "")
    return re.sub(r"[，、\s]+$", "", cleaned).strip()


def is_results_call(summary: str) -> bool:
    return bool(_RESULTS.search(summary or ""))


def deck_url(name: str | None) -> str | None:
    return DECK_BASE + name if name and re.fullmatch(r"[0-9A-Za-z_]+\.pdf", name) else None


def parse_history(markup: str) -> list[dict]:
    rows = []
    for body in _ROW.findall(markup or ""):
        cells = _CELL.findall(body)
        if len(cells) < 8:
            continue
        held = roc_date(_text(cells[2]))
        code = _text(cells[0])
        if not held or not re.fullmatch(r"\d{4,6}", code):
            continue
        zh, en = _DECK.search(cells[6]), _DECK.search(cells[7])
        summary = public_summary(_text(cells[5]))
        rows.append({"code": code, "name": _text(cells[1]), "heldOn": held, "time": _text(cells[3]), "place": _text(cells[4]),
                     "summary": summary, "resultsCall": is_results_call(summary),
                     "deckZh": zh[1] if zh else None, "deckEn": en[1] if en else None})
    return rows


def pick_reference(rows: list[dict]) -> dict | None:
    """The conference an analysis should cite: the newest one whose deck has been read, else the newest held."""
    if not rows:
        return None
    ordered = sorted(rows, key=lambda r: r["heldOn"], reverse=True)
    return next((r for r in ordered if r.get("keyPoints")), ordered[0])


def reference_line(row: dict) -> str:
    kind = "季度營運說明" if row.get("resultsCall") else "投資人會議"
    return f"{row['heldOn'].isoformat()} 法說（{kind}）：{row.get('keyPoints') or row.get('summary') or '簡報尚未整理'}"


_DISCLAIMER = re.compile(r"安全港|前瞻性(?:陳述|敘述|說明)|免責|Safe Harbor|forward-looking", re.I)
_DECK_PREFIX = re.compile(r"(?:根據|依據?)(?:這份|本)?簡報(?:內容|資料)?(?:顯示|指出|所示)?[，,]\s*")
# 「針對聯亞法說會簡報，整理重點如下：」 before the first point, and 「(註：…依規定省略。)」: about the writing, not the company.
_OPENING = re.compile(r"\A\s*[^・\n][^\n]*[：:]\s*\n\s*(?=・)")
_OWN_NOTE = re.compile(r"^[\s*]*[（(]\s*註\s*[：:].*$")
_OTHER_CURRENCY = re.compile(r"[（(]約(?:合|當)?\s*(?:美金|美元|US\$|USD)[^）)]*[）)]")
_MILLIONS = re.compile(r"([\d,]+(?:\.\d+)?)\s*[百佰]萬元|(?:NT\$|NTD)\s*([\d,]+(?:\.\d+)?)\s*(?:M(?:illion)?\b|[百佰]萬(?:元)?)")


def _in_hundred_millions(match: re.Match) -> str:
    millions = float((match[1] or match[2]).replace(",", ""))
    if millions < 100:
        return f"{millions * 100:,.0f}萬元"
    return f"{millions / 100:,.2f}".rstrip("0").rstrip(".") + "億元"


def clean_points(text: str | None) -> str | None:
    """The deck's key points as a reader needs them: NT$ millions as 億元, no US-dollar aside (one was ten times too small), no
    「根據簡報顯示」, no safe-harbour line, no opening or note about the writing. Code does this for old rows too, so no deck has to be read again."""
    if not text:
        return text
    lines = [line for line in _OPENING.sub("", text).splitlines() if not _DISCLAIMER.search(line) and not _OWN_NOTE.match(line)]
    return _MILLIONS.sub(_in_hundred_millions, _OTHER_CURRENCY.sub("", _DECK_PREFIX.sub("", "\n".join(lines)))).strip()


def deck_prompt(code: str, name: str | None, held_on: date) -> str:
    return (f"這是 {code} {name or ''} 在 {held_on.isoformat()} 法說會的簡報。只根據這份簡報，用繁體中文寫 4 到 8 行重點，"
            "每行一句、以「・」開頭。讀者想知道的是：這家公司現在賺多少、接下來會變好還是變差、公司憑什麼這樣說。\n"
            "依序寫簡報有提到的：\n"
            "1. 最近一季的營收、毛利率、每股盈餘，寫明期間與年增或季增；變化最大的一項放最前面。\n"
            "2. 公司給的指引或目標（數字與時間）。\n"
            "3. 需求、訂單與客戶進度；產能與資本支出（在哪裡、多少、何時完成）。\n"
            "4. 新產品走到哪一步（送樣、認證、量產、出貨）。\n"
            "5. 公司具體點名的營運風險。\n"
            "規則：\n"
            "- 數字與單位照簡報抄，不要換算，也不要加註其他幣別。\n"
            "- 簡報沒提的項目就省略。不要寫產品清單、公司沿革、得獎、ESG 評比、據點清單，也不要寫安全港聲明、前瞻性陳述免責這類制式文字。\n"
            "- 不要用「根據簡報」開頭。不要推測、不要評論股價、不要給投資建議。\n"
            "範例（只學寫法，不可抄其中的事實）：\n"
            "✗ ・簡報列出之主要產品涵蓋 A、B、C、D，並獲得最佳管理公司獎。\n"
            "✗ ・公司持續深耕核心客戶，展望樂觀。\n"
            "✓ ・第三季毛利率 25.9%，比上一季多 1.2 個百分點，公司說是高階電源出貨占比提高。\n"
            "✓ ・目標 2027 年 AI 產品占營收 30%，靠的是第二季開始量產的新機櫃。")


def deck_text(pdf: bytes) -> str:
    """The deck's text layer, to compare numbers with; empty when the pages are pictures or the file cannot be read."""
    from .market_reports import extract_pdf_pages
    try:
        text = "\n".join(extract_pdf_pages(pdf))
    except Exception:
        return ""
    return text if len(re.findall(r"\d", text)) >= 100 else ""


def summarise_deck(pdf: bytes, prompt: str, key: str, client=None) -> tuple[str, str] | None:
    """(key points, model) from the deck PDF via Gemini, or None when every model fails. Numbers the PDF's text does not hold are
    sent back once; they are not removed afterwards, because a deck may show some figures only inside a chart."""
    import httpx
    from .gemini_text import count_numbers, retry_prompt, unsupported_numbers
    own = client is None
    client = client or httpx.Client(timeout=180)
    data = base64.b64encode(pdf).decode("ascii")
    try:
        result = _read_deck(client, data, prompt, key)
        source = deck_text(pdf) if result else ""
        wrong = unsupported_numbers(result[0], source, table=True) if source else []
        # Most numbers "wrong" means the PDF's table text is glued together (6285), not that the note is.
        if wrong and len(wrong) * 2 <= count_numbers(result[0]):
            logger.info("Deck summary sent back for %d numbers", len(wrong))
            second = _read_deck(client, data, retry_prompt(prompt, result[0], wrong), key)
            if second and len(unsupported_numbers(second[0], source, table=True)) < len(wrong):
                result = second
        return (clean_points(result[0]) or result[0], result[1]) if result else None
    finally:
        if own:
            client.close()


def _read_deck(client, data: str, prompt: str, key: str) -> tuple[str, str] | None:
    from .news_digest import GEMINI_FALLBACK_MODELS, GEMINI_MODEL, plain_text
    for model in dict.fromkeys([GEMINI_MODEL, *GEMINI_FALLBACK_MODELS]):
        try:
            gemini_budget.reserve(model, gemini_budget.PDF_TOKENS + len(prompt))
            response = client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json={"contents": [{"parts": [{"inline_data": {"mime_type": "application/pdf", "data": data}}, {"text": prompt}]}],
                      "generationConfig": {"temperature": 0.1}})
        except gemini_budget.BudgetReached:
            return None
        except Exception as exc:
            logger.warning("Deck summary %s failed: %s", model, type(exc).__name__)
            continue
        if response.status_code == 200:
            parts = response.json()["candidates"][0]["content"]["parts"]
            text = plain_text("".join(p.get("text", "") for p in parts).strip())
            if text:
                return text, model
            continue
        logger.warning("Deck summary %s returned %s", model, response.status_code)
        if response.status_code in (400, 401, 403, 429):
            return None
    return None


class InvestorConferenceCollector:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._backfilled = False

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        await asyncio.sleep(90)  # let the app finish starting
        while True:
            try:
                await self.run_once()
                await beat("conferences")
            except Exception:
                await beat("conferences", False)
                logger.exception("Investor conference collection failed")
            await asyncio.sleep(_seconds_to_next_run(datetime.now(TPE)))

    async def run_once(self) -> dict:
        import httpx
        from ..databases.investor_conference_db import investor_conference_db as db
        from .news_digest import targets
        codes = sorted(targets()[0])
        today = datetime.now(TPE).date()
        years = [today.year - 1911] + ([today.year - 1912] if not self._backfilled else [])
        added = 0
        async with httpx.AsyncClient(timeout=40, headers={"User-Agent": "Mozilla/5.0"}) as client:
            for code in codes:
                for year in years:
                    try:
                        response = await client.post(MOPS_HISTORY, data={
                            "encodeURIComponent": "1", "step": "1", "firstin": "1", "off": "1", "TYPEK": "all",
                            "co_id": code, "year": str(year)})
                        response.raise_for_status()
                        added += await asyncio.to_thread(db.upsert, parse_history(response.text))
                    except Exception as exc:
                        logger.warning("MOPS conferences %s/%s failed: %s", code, year, type(exc).__name__)
                    await asyncio.sleep(REQUEST_GAP_SECONDS)
            self._backfilled = True
            read = await self._summarise(client, db, today)
        logger.info("Investor conferences: %d codes, %d new rows, %d decks read", len(codes), added, read)
        return {"codes": len(codes), "added": added, "read": read}

    async def _summarise(self, client, db, today: date) -> int:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            return 0
        read = 0
        for row in await asyncio.to_thread(db.pending_decks, today, DECKS_PER_RUN):
            known = await asyncio.to_thread(db.known_points, row["deckZh"])
            if known:
                await asyncio.to_thread(db.save_points, row["code"], row["heldOn"], row["deckZh"], known, "reused")
                continue
            url = deck_url(row["deckZh"])
            if not url:
                continue
            try:
                response = await client.get(url)
                response.raise_for_status()
                pdf = response.content
            except Exception as exc:
                logger.warning("Deck %s download failed: %s", row["deckZh"], type(exc).__name__)
                continue
            if not pdf.startswith(b"%PDF") or len(pdf) > MAX_DECK_BYTES:
                logger.warning("Deck %s skipped: not a PDF or too large (%d bytes)", row["deckZh"], len(pdf))
                continue
            result = await asyncio.to_thread(summarise_deck, pdf, deck_prompt(row["code"], row.get("name"), row["heldOn"]), key)
            if not result:
                break  # quota or outage: try again next run
            await asyncio.to_thread(db.save_points, row["code"], row["heldOn"], row["deckZh"], *result)
            read += 1
        return read


def _seconds_to_next_run(now: datetime) -> float:
    for day in (0, 1):
        for hour in RUN_HOURS:
            at = (now + timedelta(days=day)).replace(hour=hour, minute=5, second=0, microsecond=0)
            if at > now:
                return (at - now).total_seconds()
    return 12 * 3600


investor_conference_collector = InvestorConferenceCollector()

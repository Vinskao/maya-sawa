"""Owner-only Telegram notifications from the scheduled routines.

The bot token and the owner's chat id live in the deployment environment (Jenkins credentials), never in a routine.
Routines call POST /market/notify with the agent key; this module formats the text and sends it to that one chat.
Sending is one-way (no webhook, no reading messages), and without both settings it does nothing.

Every message belongs to one category (docs/TELEGRAM_NOTIFY.md). A new sender picks one of these kinds:
  action      the owner has to do something: rings, the same problem once a day
  move        prices and data released just now: rings except at night; move_quiet never rings
  read        written to be read at its hour: never rings
  log         a routine finished its work: kept, and told in one digest an evening (notice_digest.py)
"attention", "news" and "update" are what the routines and older senders say; `category` places them.
"""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
import re
import time

import httpx

logger = logging.getLogger(__name__)

MAX_LENGTH = 3500  # Telegram allows 4096; leave room for the header
TAIPEI = timezone(timedelta(hours=8))
QUIET_HOURS = range(0, 7)  # Taipei hours in which nothing rings
HEADERS = {"action": ("🔴", "要你處理"), "move": ("📈", "市場即時"), "read": ("📰", "定時閱讀"), "log": ("🗂", "工作回報")}
SAME_AS = {"move_quiet": "move", "digest": "log"}
_ASKS = re.compile(r"待你|需要你")
_WORK = re.compile(r"^(每週維護|年報主張萃取|市場報告｜|AI 機會池|同業比較$|LINE 每週精選|LINE 邀請函)|有人回覆$")
_SECRET = re.compile(r"\d{6,}:[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{16,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_.-]+")


def _mask(text: str) -> str:
    return _SECRET.sub("［已遮蔽］", text)


mask = _mask  # public: the stored copy of a notification is masked the same way

# A whole instrument code: not part of a word, number, date or "BTC-CRYPTO"-style identity.
_CODE = re.compile(r"https?://\S+|(?<![\w.\-/])([A-Z0-9]{2,8})(?![\w.\-/])")


def name_codes(text: str, names: dict[str, str]) -> str:
    """Write "3008 大立光" where a routine wrote only "3008". Unknown codes and codes already named stay as they are."""
    def replace(match: re.Match) -> str:
        code = match.group(1)
        if code is None:
            return match.group(0)
        name = names.get(code)
        if not name:
            return code
        nearby = text[max(0, match.start() - len(name) - 2):match.end() + len(name) + 2]
        return code if name in nearby else f"{code} {name}"
    return _CODE.sub(replace, text) if names else text


def category(kind: str, title: str = "") -> str:
    if kind in HEADERS or kind in SAME_AS:
        return kind
    if kind == "attention" or (kind == "update" and _ASKS.search(title)):
        return "action"
    if kind == "news":
        return "read"
    if kind == "update":
        return "log" if _WORK.search(title.strip()) else "read"
    raise ValueError("Unknown kind of notification")


def format_message(kind: str, title: str, body: str = "") -> str:
    """Header, text and a hashtag: tapping the tag in Telegram lists every message of that category."""
    found = category(kind, title)
    icon, label = HEADERS[SAME_AS.get(found, found)]
    text = f"{icon} {label}｜{title.strip().removeprefix('📊').strip()}" + (f"\n{body.strip()}" if body and body.strip() else "")
    text, tag = _mask(text), f"\n#{label}"
    if len(text) + len(tag) <= MAX_LENGTH:
        return text + tag
    suffix = "\n…（後續內容省略）" + tag
    fitting = text[:MAX_LENGTH - len(suffix)]
    complete, sep, _ = fitting.rpartition("\n")
    return (complete.rstrip() if sep else fitting) + suffix


RETRY_DELAYS = (2, 5)  # seconds; two alerts were lost on 2026-12-22 to a single failed connection


def _post(client: httpx.Client, url: str, payload: dict) -> httpx.Response:
    """Retry only when the message certainly did not arrive: no connection, or Telegram answered 429/5xx.
    A read timeout is not retried, because the message may have been delivered."""
    for delay in (*RETRY_DELAYS, None):
        try:
            response = client.post(url, json=payload)
            if delay is None or (response.status_code != 429 and response.status_code < 500):
                return response
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if delay is None:
                raise
        time.sleep(delay)
    raise AssertionError("unreachable")


def _history():
    from ..databases.market_notification_db import market_notification_db
    return market_notification_db


def _claims():
    from .market_automation import automation_store
    return automation_store()


def _silent(found: str, now: datetime) -> bool:
    return found not in ("action", "move") or now.astimezone(TAIPEI).hour in QUIET_HOURS


def _claim_problem(title: str, body: str, now: datetime):
    """The function that gives the claim back, or None when this problem was already told today. Numbers that change from try
    to try do not make it a new problem. Without a database the message goes out."""
    key = "notice:" + hashlib.sha256(re.sub(r"\d+", "", f"{title}\n{body}").encode()).hexdigest()[:32]
    day = now.astimezone(TAIPEI).date()
    try:
        store = _claims()
        if not getattr(store, "sessions", None):
            return lambda: None
        return (lambda: store.release(key, day)) if store.record(key, day, "") else None
    except Exception:
        logger.warning("Notification claims unavailable; sending without the once-a-day check")
        return lambda: None


def send(kind: str, title: str, body: str = "", client: httpx.Client | None = None, now: datetime | None = None) -> dict:
    found, now = category(kind, title), now or datetime.now(timezone.utc)
    if found == "log":
        try:
            _history().add("log", _mask(title), _mask(body))
            return {"sent": True, "reason": "in the evening digest"}
        except Exception:
            logger.warning("Work report could not be kept for the digest; sending it now")
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return {"sent": False, "reason": "not configured"}
    text = format_message(kind, title, body)
    give_back = lambda: None
    if found == "action":
        give_back = _claim_problem(title, body, now)
        if give_back is None:
            return {"sent": True, "reason": "already told today"}
    result = _deliver(token, chat, text, _silent(found, now), client)
    if not result["sent"]:
        try:
            give_back()
        except Exception:
            logger.warning("Notification claim could not be released")
    return result


def _deliver(token: str, chat: str, text: str, silent: bool, client: httpx.Client | None) -> dict:
    try:
        own = client is None
        client = client or httpx.Client(timeout=10)
        try:
            response = _post(client, f"https://api.telegram.org/bot{token}/sendMessage",
                             {"chat_id": chat, "text": text, "disable_web_page_preview": True, "disable_notification": silent})
        finally:
            if own:
                client.close()
        if response.status_code != 200:
            return {"sent": False, "reason": f"telegram returned {response.status_code}"}
        return {"sent": True}
    except Exception as exc:
        logger.warning("Telegram notification failed: %s", type(exc).__name__)
        return {"sent": False, "reason": type(exc).__name__}


def send_audio(title: str, body: str, audio: bytes, client: httpx.Client | None = None) -> dict:
    """Send the episode and its reading version together in the owner chat."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    caption = format_message("read", title, body)
    if not token or not chat or len(caption) > 1024 or not audio:
        return {"sent": False}
    try:
        with httpx.Client(timeout=25) if client is None else nullcontext(client) as transport:
            response = transport.post(
                f"https://api.telegram.org/bot{token}/sendAudio",
                data={"chat_id": chat, "title": _mask(title), "caption": caption, "disable_notification": "true"},
                files={"audio": ("us-premarket.mp3", audio, "audio/mpeg")},
            )
            return {"sent": response.status_code == 200 and response.json().get("ok") is True}
    except Exception as exc:
        logger.warning("Telegram market audio failed: %s", type(exc).__name__)
        return {"sent": False}

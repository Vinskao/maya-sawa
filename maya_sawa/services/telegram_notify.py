"""Owner-only Telegram notifications from the scheduled routines.

The bot token and the owner's chat id live in the deployment environment (Jenkins credentials), never in a routine.
Routines call POST /market/notify with the agent key; this module formats the text and sends it to that one chat.
Sending is one-way (no webhook, no reading messages), and without both settings it does nothing.
"""
from contextlib import nullcontext
import logging
import os
import re
import time

import httpx

logger = logging.getLogger(__name__)

MAX_LENGTH = 3500  # Telegram allows 4096; leave room for the header
PREFIX = {"update": "✅ ", "attention": "⚠️ 需要處理 · ", "news": "📢 "}  # news: macro_releases.py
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


def format_message(kind: str, title: str, body: str = "") -> str:
    if kind not in PREFIX:
        raise ValueError("kind must be 'update' or 'attention'")
    text = f"{PREFIX[kind]}{title.strip()}" + (f"\n{body.strip()}" if body and body.strip() else "")
    text = _mask(text)
    if len(text) <= MAX_LENGTH:
        return text
    suffix = "\n…（後續內容省略）"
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


def send(kind: str, title: str, body: str = "", client: httpx.Client | None = None) -> dict:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return {"sent": False, "reason": "not configured"}
    text = format_message(kind, title, body)
    try:
        own = client is None
        client = client or httpx.Client(timeout=10)
        try:
            response = _post(client, f"https://api.telegram.org/bot{token}/sendMessage",
                             {"chat_id": chat, "text": text, "disable_web_page_preview": True})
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
    caption = format_message("news", title, body)
    if not token or not chat or len(caption) > 1024 or not audio:
        return {"sent": False}
    try:
        with httpx.Client(timeout=25) if client is None else nullcontext(client) as transport:
            response = transport.post(
                f"https://api.telegram.org/bot{token}/sendAudio",
                data={"chat_id": chat, "title": _mask(title), "caption": caption},
                files={"audio": ("us-premarket.mp3", audio, "audio/mpeg")},
            )
            return {"sent": response.status_code == 200 and response.json().get("ok") is True}
    except Exception as exc:
        logger.warning("Telegram market audio failed: %s", type(exc).__name__)
        return {"sent": False}

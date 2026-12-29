"""The daily ceiling on everything this service asks Gemini, whoever asks (owner 2026-12-30: 「要總上限」).

Every request to Gemini calls `reserve` right before it is sent: chat, searches, uploads, scheduled jobs, owner tools. The
estimated cost is taken from the day's budget first, and without room, or when the count cannot be read, nothing is sent.
Members' requests stop at MEMBER_SHARE of the budget, so new accounts cannot use up what the owner and the schedules need.
"""
import json
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..core.config.config import Config
from .gemini_models import MODEL, SPARE

logger = logging.getLogger(__name__)
TPE = ZoneInfo("Asia/Taipei")
EMBEDDING = "gemini-embedding-001"
# US$ per million tokens in / out, and per search-grounded request. ai.google.dev/gemini-api/docs/pricing, 2026-12-30.
# Grounding on MODEL is free for 1,500 requests a day; the budget runs out before that many.
PRICES = {EMBEDDING: (0.15, 0.0, 0.0), MODEL: (0.10, 0.40, 0.0), SPARE: (0.25, 1.50, 0.014)}
DEAREST = PRICES[SPARE]
OUTPUT_TOKENS = 4000
PDF_TOKENS = 50_000  # an investor deck of about 190 pages; Gemini counts 258 tokens a page
_db = None


class BudgetReached(RuntimeError):
    """Nothing was sent to Gemini: today's budget is used up, or its count could not be read."""


def _database():
    global _db
    if _db is None:
        from ..databases.gemini_budget_db import GeminiBudgetDatabase
        from ..databases.market_dashboard_db import market_dashboard_db
        _db = GeminiBudgetDatabase(market_dashboard_db.engine)
    return _db


def _today() -> date:
    return datetime.now(TPE).date()


def _cap() -> int:
    return int(Config.GEMINI_DAILY_BUDGET_USD * 1_000_000)


def cost_micros(model: str, input_tokens: int, output_tokens: int = OUTPUT_TOKENS, search: bool = False) -> int:
    """Estimated micro dollars. Callers pass characters as tokens: true for Chinese, more than enough for English."""
    price_in, price_out, grounded = PRICES.get(model, DEAREST)
    return max(1, round(input_tokens * price_in + output_tokens * price_out + (grounded * 1_000_000 if search else 0)))


def reserve(model: str, input_tokens: int, output_tokens: int = OUTPUT_TOKENS, search: bool = False) -> None:
    """Call right before each request to Gemini. Raises BudgetReached instead of letting it be sent."""
    try:
        allowed = _database().take(_today(), cost_micros(model, input_tokens, output_tokens, search), _cap())
    except Exception as exc:
        logger.exception("Gemini budget cannot be read; the request is not sent")
        raise BudgetReached("Gemini budget unavailable") from exc
    if not allowed:
        logger.warning("Gemini daily budget of US$%s reached; the request is not sent", Config.GEMINI_DAILY_BUDGET_USD)
        raise BudgetReached("Gemini daily budget reached")


def is_open(member: bool) -> bool:
    """Whether a new question may start. Members stop earlier than the owner and the schedules."""
    try:
        return _database().spent(_today()) < _cap() * (Config.GEMINI_MEMBER_SHARE if member else 1)
    except Exception:
        logger.exception("Gemini budget cannot be read; treated as used up")
        return False


def reserve_chat_request(request) -> None:
    """httpx request hook of the chat model's client: also counts the SDK's own retries and the spare model."""
    body = json.loads(request.content)
    reserve(body.get("model", ""), sum(len(str(m.get("content") or "")) for m in body.get("messages", [])),
            body.get("max_completion_tokens") or body.get("max_tokens") or OUTPUT_TOKENS)

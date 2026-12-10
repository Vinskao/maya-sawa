"""Daily allowance for the Maya QA chat (2026-12-10), which runs on the paid Gemini key.

- guests (no valid token): not allowed at all
- logged-in accounts without special roles: QA_DAILY_LIMIT_STANDARD (3) a day
- accounts with other roles (e.g. manage-users): QA_DAILY_LIMIT_PRIVILEGED a day
- usernames in QA_UNLIMITED_USERNAMES (chiaki): unlimited
The day rolls over at midnight Asia/Taipei. Counts live in Redis, in memory if Redis is down.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, Optional
from zoneinfo import ZoneInfo

from ..config.config import Config
from ..database.connection_pool import get_pool_manager

logger = logging.getLogger(__name__)

_memory_counts: Dict[str, int] = {}
_TZ = ZoneInfo("Asia/Taipei")

LOGIN_REQUIRED_ANSWER = "Maya 的問答需要先登入才能使用喔。請登入後再來問我。"
LOGIN_REQUIRED_ANSWER_EN = "Please log in to chat with Maya."


def refusal_answer(reason: str, language: str, limit: int) -> str:
    english = (language or "").lower() == "english"
    if reason == "login_required":
        return LOGIN_REQUIRED_ANSWER_EN if english else LOGIN_REQUIRED_ANSWER
    if english:
        return f"You've used today's {limit} questions. Please come back tomorrow."
    return f"今天的 {limit} 次提問已經用完了，明天再來找 Maya 吧。"


def _is_unlimited(claims: dict) -> bool:
    names = {n.strip().lower() for n in Config.QA_UNLIMITED_USERNAMES.split(",") if n.strip()}
    return str(claims.get("preferred_username") or "").lower() in names


def _limit_for(claims: dict) -> int:
    roles = set(claims.get("_roles") or [])
    privileged = claims.get("_is_manage_users") or bool(roles & set(Config.QA_PRIVILEGED_ROLES.split(",")))
    return Config.QA_DAILY_LIMIT_PRIVILEGED if privileged else Config.QA_DAILY_LIMIT_STANDARD


def _increment(key: str) -> int:
    redis_client = get_pool_manager().get_redis_connection()
    if redis_client:
        try:
            count = int(redis_client.incr(key))
            if count == 1:
                redis_client.expire(key, 2 * 24 * 3600)
            return count
        except Exception as exc:
            logger.warning("QA daily quota Redis unavailable, using memory: %s", exc)
    _memory_counts[key] = _memory_counts.get(key, 0) + 1
    return _memory_counts[key]


def check_daily_quota(claims: Optional[dict]) -> Optional[dict]:
    """Return None when the question may go ahead, else {"reason", "limit"}. Counts the attempt."""
    if not claims:
        return {"reason": "login_required", "limit": 0}
    if _is_unlimited(claims):
        return None
    limit = _limit_for(claims)
    subject = claims.get("sub") or claims.get("preferred_username") or "unknown"
    day = datetime.now(_TZ).strftime("%Y-%m-%d")
    if _increment(f"qa_daily:{subject}:{day}") > limit:
        return {"reason": "daily_limit", "limit": limit}
    return None

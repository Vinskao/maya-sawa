"""Likes of our own posts, read back into the feedback table (docs/FEEDBACK.md).

A like is not an answer to "was it useful", so it is counted apart. What was read, and why a channel could not be read, is kept
for the Palais: a channel with no like yet and a channel without permission must not look the same.
"""
import json
import logging
import re
from datetime import datetime, timedelta

import httpx

from ..feedback_links import thing_of
from .meta import AuthError, PublishError
from .service_promo import _read

logger = logging.getLogger(__name__)
STATE = "feedback:reads"
CHANNELS = ("threads", "instagram", "facebook")   # LinkedIn gives the numbers of a member's post to registered companies only
NOT_ALLOWED = re.compile(r"^\(#(?:10|200)\)|requires the '")   # not the words for a deleted post, which speak of permissions too
DAYS = 14
MOST = 40   # posts of one channel in one round


def status(outbox) -> dict:
    try:
        found = json.loads(outbox.get(STATE) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def refresh(outbox, db, tokens: dict, now: datetime, client=None) -> dict:
    client = client or httpx.Client(timeout=30)
    recent = [post for post in outbox.posts() if post["state"] == "published" and post["postId"]
              and now - datetime.fromisoformat(post["sourceUpdatedAt"]) <= timedelta(days=DAYS)]
    found = {}
    for channel in CHANNELS:
        read, tried, why = 0, 0, None if tokens.get(channel) else "token"
        for post in [post for post in reversed(recent) if post["channel"] == channel][:MOST] if not why else []:
            tried += 1
            try:
                numbers = _read(channel, post["postId"], tokens[channel], client) or {}
            except (PublishError, httpx.HTTPError, KeyError) as exc:
                logger.warning("Likes unavailable for a %s post: %s", channel, type(exc).__name__)
                if isinstance(exc, AuthError) or NOT_ALLOWED.search(str(exc)):   # the same for every post
                    why = "token" if isinstance(exc, AuthError) else "permission"
                    break
                continue
            read += 1
            db.votes(channel, *thing_of(post["id"]), post["postId"], "like", int(numbers.get("likes") or 0), now=now)
        if tried and not read and why is None:
            why = "failed"
        found[channel] = {"ok": why is None, "posts": read, "at": now.isoformat(), "why": why}
    outbox.set(STATE, json.dumps(found))
    return found


def refresh_now(outbox) -> dict:
    """Every six hours, with the tokens the publisher already holds."""
    from datetime import timezone

    from ...databases.feedback_db import feedback_db
    from .service_promo import read_tokens
    return refresh(outbox, feedback_db, read_tokens(outbox), datetime.now(timezone.utc))

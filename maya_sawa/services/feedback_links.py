"""Addresses where a reader of a post, a film, an episode or a mail answers with one press (docs/FEEDBACK.md).

The page behind them is the frontend's src/pages/feedback/[channel]/[item].astro.
"""
import re

SITE = "https://tymultiverse.cc"
WORDS = {"useful": "有幫助", "okay": "普通", "unclear": "不太懂"}


def address(channel: str, kind: str, target: str, answer: str | None = None, site: str = SITE) -> str:
    from ..databases.feedback_db import ANSWERS, CHANNELS, KINDS, TARGET_PATTERN   # opens the database, so not while a text module loads
    if channel not in CHANNELS or kind not in KINDS or not re.match(TARGET_PATTERN, target) or (answer and answer not in ANSWERS):
        raise ValueError("Unknown channel, kind, thing or answer")
    return f"{site}/feedback/{channel}/{kind}-{target}" + (f"?a={answer}" if answer else "")


def thing_of(source_key: str) -> tuple[str, str]:
    """What a post of the outbox is about: stock:2330:46 is ("stock", "2330.46")."""
    kind, code, revision = source_key.split(":")
    if kind in ("stock", "macro"):
        return kind, f"{code}.{revision}"
    return ("article", code) if kind == "blog" else ("post", code)

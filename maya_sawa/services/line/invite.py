"""The invitation to a daily reading as a LINE message, the days it is worth a broadcast, and the feedback buttons.

A broadcast costs one message per friend and the free plan has 200 a month (docs/LINE_OFFICIAL_ACCOUNT.md). The Saturday
digest is the oldest promise, so Mondays and Wednesdays are only used when every Saturday left in the month stays paid for.
"""
import calendar
import os
import re
from datetime import date

from ...databases.feedback_db import ANSWERS, KINDS, REASONS, TARGET_PATTERN
from ..invitation import CLOSING, NAME, NOTE, clock, day_name, length

SITE = "https://tymultiverse.cc"
PLANS = ((0, 2, 5), (2, 5), (5,))   # Monday, Wednesday and Saturday; the first plan the messages left this month cover
TAP = "fb"
ANSWER_LABELS = {"useful": "有幫助", "okay": "普通", "unclear": "不太懂"}
REASON_LABELS = {"long": "太長", "hard": "太難", "known": "都知道了", "wrong": "內容有誤", "sound": "聲音不清楚"}
NAVY, INK, MUTED, ACCENT, PAPER = "#091234", "#2C385C", "#626E8E", "#2452D2", "#F4F8FF"
MAX_ROWS = 6


def enabled() -> bool:
    return os.getenv("LINE_INVITATION_ENABLED", "true").lower() == "true"


def plan(today: date, friends: int, left: int | None) -> tuple[int, ...]:
    """The weekdays to send on for the rest of this month. Counted for some more people than today: friends join meanwhile."""
    if left is None:
        return PLANS[0]
    people = friends + max(2, friends // 5)
    month = range(today.day, calendar.monthrange(today.year, today.month)[1] + 1)
    for days in PLANS[:-1]:
        if people * sum(today.replace(day=day).weekday() in days for day in month) <= left:
            return days
    return PLANS[-1]


# ---- the buttons ----

def _tap(kind: str, target: str, answer: str, reason: str | None = None) -> dict:
    label = REASON_LABELS[reason] if reason else ANSWER_LABELS[answer]
    return {"type": "postback", "label": label, "data": "|".join((TAP, kind, target, answer, reason or "")), "displayText": label}


def answers(kind: str, target: str) -> list[dict]:
    return [_tap(kind, target, answer) for answer in ANSWERS]


def reasons(kind: str, target: str, answer: str) -> list[dict]:
    return [_tap(kind, target, answer, reason) for reason in REASONS if reason != "sound" or kind in ("reading", "video")]


def read_tap(data: str) -> tuple[str, str, str, str | None] | None:
    """(kind, target, answer, reason) of one of our own buttons; None for any other tap."""
    parts = (data or "").split("|")
    if len(parts) != 5 or parts[0] != TAP:
        return None
    _, kind, target, answer, reason = parts
    if kind not in KINDS or kind == "test" or answer not in ANSWERS or not re.match(TARGET_PATTERN, target):
        return None
    if reason and (reason not in REASONS or answer == "useful"):
        return None
    return kind, target, answer, reason or None


# ---- the message ----

def _text(text: str, **style) -> dict:
    return {"type": "text", "text": text, "wrap": True, "color": INK, **style}


def _row(part: dict, name: str | None) -> dict:
    subject = [_text(part["topic"][:60], weight="bold", color=NAVY, size="sm")]
    if name:
        subject.append(_text(name, size="xs", color=MUTED))
    time = [_text(clock(part["at"]), weight="bold", color=ACCENT, size="sm", flex=0)] if part["at"] is not None else []
    return {"type": "box", "layout": "horizontal", "spacing": "md", "contents": [*time, {"type": "box", "layout": "vertical", "contents": subject}]}


def message(item: dict) -> dict:
    """`item`: what services/invitation.py returns. The picture has the faces and names, the text below it the programme."""
    day, title = item["day"], item["title"][:80]
    listen = {"type": "uri", "label": "收聽這一集", "uri": f"{SITE}/tools/reading/{day}?utm_source=line&utm_campaign=invite-{day}"}
    names = {person["id"]: person["name"] for person in item["speakers"]}
    rows = [part for part in item["programme"] if part["topic"] != CLOSING][:MAX_ROWS]
    body = [_text(title, weight="bold", size="lg", color=NAVY), {"type": "separator", "margin": "lg", "color": "#D4DDF0"},
            *({**_row(part, names[part["speaker"]] if len(names) > 1 else None), "margin": "lg"} for part in rows),
            _text("，".join(filter(None, [length(item["seconds"]), "免費，不用報名"])), size="sm", margin="lg")]
    footer = [{"type": "button", "style": "primary", "color": ACCENT, "height": "sm", "action": listen},
              _text("聽完了嗎？按一下告訴我們", size="xs", color=MUTED, align="center", margin="lg"),
              {"type": "box", "layout": "horizontal", "spacing": "sm", "margin": "sm",
               "contents": [{"type": "button", "style": "secondary", "height": "sm", "action": action} for action in answers("reading", day)]},
              _text(NOTE, size="xxs", color=MUTED, margin="lg")]
    return {"type": "flex", "altText": f"{day_name(day)}{NAME}：{title}", "contents": {
        "type": "bubble", "size": "giga",
        "hero": {"type": "image", "url": f"{SITE}/maya-sawa/market/publishing/invitations/{day}/line.png", "size": "full",
                 "aspectRatio": "256:169", "aspectMode": "cover", "action": listen},
        "body": {"type": "box", "layout": "vertical", "contents": body},
        "footer": {"type": "box", "layout": "vertical", "contents": footer},
        "styles": {"body": {"backgroundColor": PAPER}, "footer": {"backgroundColor": PAPER}}}}

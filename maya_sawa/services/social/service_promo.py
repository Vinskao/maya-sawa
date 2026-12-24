"""Promotion of the site's services: one post a day about one standalone entry (docs/SERVICE_PROMOTION.md).

Owner's rule of 2026-12-24: every service is promoted through this system. The texts live next to the services, in the
frontend (`src/scripts/tools/promos.ts`, served as /api/tools/promos.json), so a service that is added there is promoted
without a change here. Sending, retries and "never twice" are the outbox's (`runner.run_once`, id `service:{tool}.{angle}:{round}`).
"""
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from .. import invitation as invitations
from . import card_promo, comparison_promo, invitation_promo
from .meta import GRAPH, THREADS, PublishError, _call

logger = logging.getLogger(__name__)
TAIPEI = ZoneInfo("Asia/Taipei")
SITE = "https://tymultiverse.cc"
KIND, PLAN, REACTIONS = "service", "service_promo:plan", "service_promo:reactions"
HOURS = range(12, 22)  # Taipei hours in which the post of the day may go out
MAX_TEXT = 400  # with the address and the note it stays under Threads' 500
QUIET_POSTS, REST = 3, timedelta(days=28)  # nobody came after three posts: try again in four weeks
REPEAT_AFTER = timedelta(days=30)
KEEP_PLAN = 800
_ID = re.compile(r"[a-z0-9-]{1,24}")
_FILM = re.compile(r"/assets/media/[a-z0-9-]+\.mp4(\?v=\d+)?")


def enabled() -> bool:
    return os.getenv("SERVICE_PROMOTION_ENABLED", "false").lower() == "true"


def videos_enabled() -> bool:
    """A service with a film is posted as a video, or not at all: it waits until the owner has seen the texts and said yes."""
    return os.getenv("SERVICE_PROMOTION_VIDEO_ENABLED", "false").lower() == "true"


def valid_services(body) -> list[dict]:
    """The entries that are safe to post: our own pages and pictures, and texts that fit."""
    def ok(item):
        return (isinstance(item, dict) and _ID.fullmatch(str(item.get("id"))) and item.get("path") == f"/tools/{item['id']}"
                and re.fullmatch(r"/assets/tools/[a-z0-9-]+\.png", str(item.get("image"))) and isinstance(item.get("title"), str)
                and isinstance(item.get("note"), str) and isinstance(item.get("posts"), list) and item["posts"]
                and ("video" not in item or _FILM.fullmatch(str(item["video"])))
                and all(isinstance(post, dict) and _ID.fullmatch(str(post.get("id"))) and isinstance(post.get("text"), str)
                        and 0 < len(post["text"]) <= MAX_TEXT for post in item["posts"]))
    return [item for item in (body or {}).get("services", []) if ok(item)]


def fetch_services(client=None) -> list[dict]:
    base = os.getenv("SERVICE_PROMOTION_SITE", SITE).rstrip("/")
    response = (client or httpx).get(f"{base}/api/tools/promos.json", timeout=15)
    response.raise_for_status()
    return valid_services(response.json())


# ---- which post is next ----

def plan(outbox) -> list[dict]:
    """Every post that was ever chosen, oldest first."""
    try:
        rows = json.loads(outbox.get(PLAN) or "[]")
    except ValueError:
        return []
    return rows if isinstance(rows, list) else []


def save_plan(outbox, rows):
    outbox.set(PLAN, json.dumps(rows[-KEEP_PLAN:], ensure_ascii=False))


def _own(rows) -> list[dict]:
    """Posts about a whole service. The comparisons are a series of their own and do not use up a service's turn."""
    return [row for row in rows if not row.get("series")]


def due_today(rows, now) -> bool:
    now, rows = now.astimezone(TAIPEI), _own(rows)
    return now.hour in HOURS and not (rows and datetime.fromisoformat(rows[-1]["at"]).astimezone(TAIPEI).date() >= now.date())


def _best(services, rows, visits, now):
    """(service, angle, round): least promoted service first, then the one that brings most people; unused angles first."""
    def used(service):
        return [row for row in _own(rows) if row["code"].split(".")[0] == service["id"]]

    def visitors(service):
        """People who came from somewhere: opening the page directly says nothing about the posts."""
        return sum(people for source, people in (visits.get(service["id"]) or {}).get("sources", {}).items() if source != "direct")

    ready = [item for item in services if "video" not in item or videos_enabled()]
    for service in sorted(ready, key=lambda item: (len(used(item)), -visitors(item) if used(item) else 0)):  # first posts: the site's order
        earlier = used(service)
        if len(earlier) >= QUIET_POSTS and not visitors(service) and now - datetime.fromisoformat(earlier[-1]["at"]) < REST:
            continue
        codes = [row["code"] for row in earlier]
        for angle in service["posts"]:
            if f"{service['id']}.{angle['id']}" not in codes:
                return service, angle, 1
        brought = (visits.get(service["id"]) or {}).get("posts", {})
        for angle in sorted(service["posts"], key=lambda item: -brought.get(item["id"], 0)):
            times = [row for row in earlier if row["code"] == f"{service['id']}.{angle['id']}"]
            if brought.get(angle["id"], 0) and now - datetime.fromisoformat(times[-1]["at"]) >= REPEAT_AFTER:
                return service, angle, max(row["round"] for row in times) + 1
    return None


def _entry(found, now):
    service, angle, turn = found
    return {"code": f"{service['id']}.{angle['id']}", "round": turn, "at": now.astimezone(timezone.utc).isoformat(), "title": service["title"],
            "text": angle["text"], "path": service["path"], "image": service["image"], "note": service["note"],
            **({"video": service["video"]} if "video" in service else {})}


def pick(services, rows, visits, now):
    """The post of today, or None: already posted today, not the hour, or nothing worth posting."""
    found = _best(services, rows, visits, now) if due_today(rows, now) else None
    return _entry(found, now) if found else None


# ---- what the publisher sees ----

def as_source(entry) -> dict:
    return {**entry, "id": f"{KIND}:{entry['code']}:{entry['round']}", "productType": KIND, "revision": entry["round"],
            "updatedAt": entry["at"], "content": entry["text"]}


def tool_visits() -> dict:
    from ...databases.reader_events_db import reader_events_db
    return {row["tool"]: row for row in reader_events_db.tool_visits(days=90)}


def sources(outbox, now, fetch=fetch_services, visits=tool_visits, comparisons=comparison_promo.read_comparisons,
            cards=card_promo.read_cards, invitation=invitations.read) -> list[dict]:
    """The posts of the last week for the outbox; chooses today's first. Trouble here never blocks the other posts."""
    if not enabled():
        return []
    rows = plan(outbox)
    if invitation_promo.enabled() and now.astimezone(TAIPEI).hour in invitation_promo.HOURS:
        try:
            entry = invitation_promo.pick(invitation(), rows, now)
            if entry:
                rows.append(entry)
                save_plan(outbox, rows)
        except Exception as exc:
            logger.warning("Invitation skipped this run: %s", type(exc).__name__)
    if now.astimezone(TAIPEI).hour in comparison_promo.HOURS:
        try:
            entry = comparison_promo.pick(comparisons(), rows, now)
            if entry:
                rows.append(entry)
                save_plan(outbox, rows)
        except Exception as exc:
            logger.warning("Comparison promotion skipped this run: %s", type(exc).__name__)
    if due_today(rows, now):
        try:
            entry = pick(fetch(), rows, visits(), now)
            if entry:
                rows.append(entry)
                save_plan(outbox, rows)
        except Exception as exc:
            logger.warning("Service promotion skipped this run: %s", type(exc).__name__)
    if card_promo.enabled() and now.astimezone(TAIPEI).hour in card_promo.HOURS:
        try:
            entry = card_promo.pick(cards(), rows, now)
            if entry:
                rows.append(entry)
                save_plan(outbox, rows)
        except Exception as exc:
            logger.warning("Data card promotion skipped this run: %s", type(exc).__name__)
    return [as_source(row) for row in rows if now - datetime.fromisoformat(row["at"]) < timedelta(days=7)]


def current(outbox, code, now=None):
    """None while switched off, so a post that is still waiting is dropped instead of sent."""
    if not enabled():
        return None
    found = [row for row in plan(outbox) if row["code"] == code]
    if found and found[-1].get("series") == invitation_promo.SERIES and not (
            invitation_promo.enabled() and invitation_promo.still_today(found[-1], now or datetime.now(timezone.utc))):
        return None
    if found and found[-1].get("series") == card_promo.SERIES and not card_promo.enabled():
        return None
    if found and "video" in found[-1] and not videos_enabled():
        return None
    return as_source(found[-1]) if found else None


def post_text(source, platform) -> str:
    address = f"{SITE}{source['path']}?utm_source={platform}&utm_campaign={source['code'].split('.', 1)[1]}"
    if platform == "instagram":  # captions have no links, so this one is written to be typed
        address = f"{SITE.removeprefix('https://')}{source['path']}"
    return "\n".join([source["text"], address] + (["", source["note"]] if source["note"] else []))


def image_url(source) -> str:
    return f"{SITE}{source['image']}"


def video_url(source) -> str | None:
    return f"{SITE}{source['video']}" if source.get("productType") == KIND and source.get("video") else None


# ---- how it went ----

def _sum(answer, name):
    return ((answer.get(name) or {}).get("summary") or {}).get("total_count")


def _read(channel, post_id, token, client):
    if channel == "threads":
        data = _call(client, "GET", f"{THREADS}/{post_id}/insights", token, metric="views,likes,replies,reposts")["data"]
        return {item["name"]: (item.get("values") or [{}])[0].get("value", (item.get("total_value") or {}).get("value")) for item in data}
    if channel == "facebook":
        fields = "likes.summary(true).limit(0),comments.summary(true).limit(0)" + (",shares" if "_" in post_id else "")   # a film's id has no "_" and no shares
        found = _call(client, "GET", f"{GRAPH}/{post_id}", token, fields=fields)
        return {"likes": _sum(found, "likes"), "replies": _sum(found, "comments"), "reposts": (found.get("shares") or {}).get("count", 0)}
    if channel == "instagram":
        found = _call(client, "GET", f"{GRAPH}/{post_id}", token, fields="like_count,comments_count")
        return {"likes": found.get("like_count"), "replies": found.get("comments_count")}
    return None


def _reactions(outbox) -> dict:
    try:
        found = json.loads(outbox.get(REACTIONS) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def refresh_reactions(outbox, tokens, now, notify, client=None) -> int:
    """Read likes and replies of the posts of the last 30 days. The owner is told about new replies, so somebody answers them."""
    client = client or httpx.Client(timeout=30)
    titles = {f"{KIND}:{row['code']}:{row['round']}": row["title"] for row in plan(outbox)}
    known, read = _reactions(outbox), 0
    for post in outbox.posts():
        if post["id"] not in titles or post["state"] != "published" or not tokens.get(post["channel"]) \
                or now - datetime.fromisoformat(post["sourceUpdatedAt"]) > timedelta(days=30):
            continue
        key = f"{post['id']}|{post['channel']}"
        try:
            numbers = _read(post["channel"], post["postId"], tokens[post["channel"]], client)
        except (PublishError, KeyError) as exc:
            logger.warning("Reactions unavailable for a %s post: %s", post["channel"], type(exc).__name__)
            continue
        if numbers is None:
            continue
        numbers = {name: int(value) for name, value in numbers.items() if isinstance(value, (int, float))}
        if numbers.get("replies", 0) > known.get(key, {}).get("replies", 0):
            notify(f"{titles[post['id']]} 有人回覆", f"{post['channel']} 這篇現在有 {numbers['replies']} 則回覆，回一下會讓更多人看到：\n{post['url']}")
        known[key], read = numbers, read + 1
    outbox.set(REACTIONS, json.dumps(known))
    return read


def summary(outbox, services, visits, now, cards=()) -> dict:
    """The owner's view: every post with its numbers, newest first, and what goes out next."""
    states, reactions, rows = {}, _reactions(outbox), plan(outbox)
    for post in outbox.posts():
        if post["id"].startswith(f"{KIND}:"):
            states.setdefault(post["id"], {})[post["channel"]] = {"state": post["state"], "url": post["url"],
                                                                 **reactions.get(f"{post['id']}|{post['channel']}", {})}
    posts = []
    for row in reversed(rows):
        tool, angle = row["code"].split(".", 1)
        posts.append({"tool": tool, "angle": angle, "title": row["title"], "text": row["text"], "at": row["at"],
                      "visitors": (visits.get(tool) or {}).get("posts", {}).get(angle, 0), "channels": states.get(as_source(row)["id"], {})})
    found = _best(services, rows, visits, now)
    upcoming = _entry(found, now) if found else None
    return {"enabled": enabled(), "posts": posts[:30], "next": upcoming and {"title": upcoming["title"], "text": upcoming["text"], "path": upcoming["path"]},
            "cards": card_promo.summary(cards, rows, now)}


def owner_view(outbox) -> dict:
    try:
        services = fetch_services()
    except Exception:
        services = []
    try:
        cards = card_promo.read_cards()
    except Exception:
        cards = []
    return summary(outbox, services, tool_visits(), datetime.now(timezone.utc), cards)


def read_tokens(outbox) -> dict:
    """What reading numbers needs, with the tokens the publisher already holds."""
    from . import meta
    from .runner import threads_token
    tokens = {"threads": threads_token(outbox)}
    page = os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()
    if page:
        try:
            tokens["facebook"] = tokens["instagram"] = meta.discover_page(page).get("page_token") or page
        except PublishError:
            logger.warning("Facebook Page lookup failed; its reactions are not read this time")
    return tokens


def refresh_now(outbox) -> int:
    """Every six hours."""
    from .. import telegram_notify
    if not plan(outbox):
        return 0
    return refresh_reactions(outbox, read_tokens(outbox), datetime.now(timezone.utc), lambda title, body: telegram_notify.send("update", title, body))

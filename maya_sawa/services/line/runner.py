"""The loop that sends the weekly digest and the invitations to the daily reading, and the webhook work.
Off until LINE_CHANNEL_ACCESS_TOKEN and LINE_CHANNEL_SECRET are both set."""
import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import digest, invite, menu, replies
from .client import LineClient, LineRefused, LineUnknown, text_message, with_choices
from ..schedule_log import beat

logger = logging.getLogger(__name__)
TAIPEI = ZoneInfo("Asia/Taipei")
SEND_WEEKDAY, SEND_FROM, SEND_UNTIL = 5, 10, 18   # Saturday, Taiwan hours: after the U.S. week has closed
WAIT_UNTIL = time(11, 30)   # the reading is approved a little after ten; without one the digest goes out alone
CHECK_SECONDS = 600
DAY_KEY = "line:day"
WEEK_KEY, SENT_COMPARISONS, WEBHOOK_KEY, WEBHOOK_ALERT = "line:week", "line:comparisons", "line:webhook", "line:webhook_off"
MENU_KEY = "line:menu"
WEBHOOK_URL = os.getenv("LINE_WEBHOOK_URL", "https://tymultiverse.cc/maya-sawa/line/webhook")


def credentials() -> tuple[str, str] | None:
    token, secret = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip(), os.getenv("LINE_CHANNEL_SECRET", "").strip()
    return (token, secret) if token and secret else None


def week_of(now: datetime) -> str:
    year, week, _ = now.astimezone(TAIPEI).isocalendar()
    return f"{year}-W{week:02d}"


def friends_of(client, local: datetime) -> int | None:
    """LINE needs about a day to count, so an earlier day answers while yesterday's figure is not ready."""
    for back in (1, 2, 3):
        found = client.friends(f"{local - timedelta(days=back):%Y%m%d}")
        if found is not None:
            return found
    return None


def run_day(state, client, load, invited, now: datetime, notify) -> str:
    """At most one broadcast a day: the invitation to today's reading, on Saturday together with the weekly digest because
    one request costs one message per friend. `load()` returns the digest's material, `invited()` today's invitation or None."""
    local = now.astimezone(TAIPEI)
    saturday = local.weekday() == SEND_WEEKDAY
    key, mark = (WEEK_KEY, week_of(now)) if saturday else (DAY_KEY, local.date().isoformat())
    wanted = saturday or (invite.enabled() and local.weekday() in invite.PLANS[0])
    if not wanted or not SEND_FROM <= local.hour < SEND_UNTIL or state.get(key) == mark:
        return "not due"
    invitation = invited() if invite.enabled() else None
    if not (invitation and invitation["seconds"]):
        invitation = None
        if not saturday or (invite.enabled() and local.time() < WAIT_UNTIL):
            return "waiting for the reading"
    messages, comparison, text = [invite.message(invitation)] if invitation else [], None, None
    if saturday:
        sent, material = set(json.loads(state.get(SENT_COMPARISONS) or "[]")), load()
        comparison = digest.pick_comparison(material["comparisons"], sent, now)
        text = digest.build(digest.pick_stocks(material["stocks"], now), comparison, material["macro"], local)
        messages += [text_message(text)] if text else []
    if not messages:
        state.set(key, mark)
        return "nothing new"
    try:
        friends, left = friends_of(client, local), client.remaining()
        if not saturday:
            if friends is None:
                return "friends unknown"   # asked again in ten minutes; the allowance is not spent on a guess
            if local.weekday() not in invite.plan(local.date(), friends, left):
                state.set(key, mark)
                return "kept for Saturday"
        elif friends is not None and left is not None and friends > left:
            state.set(key, mark)
            notify("LINE 這週沒有發", f"好友 {friends} 人，本月免費則數只剩 {left} 則，發一篇會超過。下個月會自動恢復；要每週都發就得升級 LINE 方案。")
            return "over quota"
        wrong = client.problem(messages[:1]) if invitation else None
        if wrong:
            notify("LINE 邀請函的格式被拒絕", wrong + ("\n這次只發每週精選。" if text else ""))
            messages, invitation = messages[1:], None
            if not messages:
                state.set(key, mark)
                return "refused"
        # The key stays the same for the whole day, so a repeat after a lost answer or a restart cannot reach friends twice.
        client.broadcast(messages, str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://tymultiverse.cc/line/{mark}")))
    except LineUnknown as exc:
        logger.warning("LINE broadcast: %s; trying again", exc)
        return "try again"
    except LineRefused as exc:
        state.set(key, mark)
        notify("LINE 這則沒有發出", f"LINE 拒絕了這則訊息：{exc}")
        return "refused"
    state.set(key, mark)
    if comparison:
        state.set(SENT_COMPARISONS, json.dumps(sorted(sent | {comparison["id"]})))
    told = [f"分享會邀請函：{invitation['title']}"] if invitation else []
    notify("LINE 每週精選已發出" if text else "LINE 邀請函已發出", "\n\n".join(told + ([text] if text else [])), "update")
    return "sent"


def connect_webhook(state, client, notify) -> None:
    """Point LINE at this service once, and say so once if the owner still has to switch the webhook on."""
    if state.get(WEBHOOK_KEY) != WEBHOOK_URL:
        client.set_webhook(WEBHOOK_URL)
        state.set(WEBHOOK_KEY, WEBHOOK_URL)
    if client.webhook().get("active"):
        state.delete(WEBHOOK_ALERT)
    elif state.get(WEBHOOK_ALERT) is None:
        state.set(WEBHOOK_ALERT, "off")
        notify("LINE 自動回覆還沒打開", "請到 LINE Developers → 你的 channel → Messaging API，把「Use webhook」打開。")


def show_menu(state, client) -> None:
    """Put up the menu once, and again only when its picture or buttons changed. The one it replaces is removed."""
    known = json.loads(state.get(MENU_KEY) or "{}")
    if known.get("version") == menu.version():
        return
    menu_id = client.add_menu(menu.MENU, menu.PICTURE.read_bytes())
    state.set(MENU_KEY, json.dumps({"version": menu.version(), "id": menu_id}))
    if known.get("id"):
        client.remove_menu(known["id"])


# ---- production wiring ----

def _state():
    from ...databases.market_dashboard_db import market_dashboard_db
    from ..social.outbox import SocialOutbox
    return SocialOutbox(market_dashboard_db.engine)


def _notify(title: str, body: str, kind: str = "attention") -> None:
    from .. import telegram_notify
    telegram_notify.send(kind, title, body)


def names() -> dict[str, str]:
    """Every stock with a public analysis and its company name."""
    from ...databases.market_ai_analysis_db import market_ai_analysis_db
    from ...databases.market_industry_db import market_industry_db
    from ..company_names import company_names, plain_name

    def research():
        found = []
        for row in market_ai_analysis_db.list("research"):
            try:
                found.append({"code": row["code"], "name": json.loads(row["content"]).get("name")})
            except (ValueError, AttributeError):
                continue
        return found
    known = company_names(market_industry_db.names, research)
    return {row["code"]: plain_name(known.get(row["code"]), row["code"]) for row in market_ai_analysis_db.list("stock")}


def read(kind: str, code: str) -> dict | None:
    from ...databases.market_ai_analysis_db import market_ai_analysis_db
    from ..company_names import plain_name
    from ..social.sources import with_company_name
    source = with_company_name(market_ai_analysis_db.read(kind, code).get("analysis"))
    return {**source, "name": plain_name(source["name"], code)} if source and source.get("name") else source


def load() -> dict:
    """The same public material the other channels post: analyses with a reader section and a research report behind them."""
    from ...databases.market_ai_analysis_db import market_ai_analysis_db
    from ...databases.market_industry_db import market_industry_db
    from ...databases.market_reports_db import market_reports_db
    from ..social.post_text import postable
    known, covered = names(), market_reports_db.report_codes()
    stocks = [{**row, "name": known.get(row["code"], ""), "history": market_ai_analysis_db.read("stock", row["code"])["history"]}
              for row in postable(market_ai_analysis_db.list("stock"), covered)]
    groups = {group["id"].upper(): group["name"]["zh"] for group in market_industry_db.list_groups()}
    comparisons = [{"id": row["code"], "name": groups[row["code"].upper()], "content": row["content"], "updatedAt": row["updatedAt"]}
                   for row in market_ai_analysis_db.list("peer") if row["code"].upper() in groups]
    return {"stocks": stocks, "comparisons": comparisons, "macro": market_ai_analysis_db.read("macro", "US")["analysis"]}


def todays() -> dict | None:
    """Today's invitation with its picture already drawn: a broadcast must not show an empty frame, nor stop the digest."""
    from .. import invitation
    from ..social import invitation_promo
    try:
        found = invitation.read()
        if found and found["seconds"]:
            invitation_promo.render(found, "line")
        return found
    except Exception:
        logger.exception("Today's invitation is not usable")
        return None


def invited() -> dict | None:
    from .. import invitation
    return invitation.latest()


def keep_feedback(visitor: str, channel: str, kind: str, target: str, answer: str, reason: str | None) -> None:
    from ...databases.feedback_db import feedback_db
    feedback_db.record(visitor, channel, kind, target, answer, reason)


def _judged(tap, person: str) -> dict:
    """Keep what a button said. The person becomes a one-way code made for this one thing (docs/FEEDBACK.md)."""
    from ...databases.feedback_db import pseudonym
    kind, target, answer, reason = tap
    try:
        keep_feedback(pseudonym(os.getenv("LINE_CHANNEL_SECRET", ""), person, f"{kind}:{target}"), "line", kind, target, answer, reason)
    except Exception:
        logger.exception("LINE feedback could not be stored")
        return text_message("剛剛沒有存到，麻煩再按一次。", invite.answers(kind, target))
    if reason:
        return text_message("記下來了，謝謝你！", replies.CHOICES)
    if answer == "useful":
        return text_message("謝謝，收到了！", replies.CHOICES)
    return text_message("謝謝告訴我們。哪裡不夠好？按一個就好，不按也沒關係。", invite.reasons(kind, target, answer))


def _reply_to(event: dict) -> dict | None:
    kind, message = event.get("type"), event.get("message") or {}
    if kind == "follow":
        return text_message(replies.WELCOME, replies.CHOICES)
    if kind == "postback":
        tap = invite.read_tap((event.get("postback") or {}).get("data", ""))
        return _judged(tap, event["source"].get("userId") or event["replyToken"]) if tap else None
    if kind != "message" or message.get("type") != "text":
        return None
    asked = message.get("text", "")
    if replies.normal(asked) in replies.INVITE_WORDS:
        found = invited()
        return with_choices(invite.message(found), replies.CHOICES) if found else text_message(replies.NO_INVITATION, replies.CHOICES)
    text, about = replies.answer(asked, names, read)
    return text_message(text, (*invite.answers(*about), *replies.CHOICES) if about else replies.CHOICES)


def handle(events: list[dict], client=None) -> int:
    """Answer text messages, buttons and new friends. Nothing about the sender is stored or logged; feedback keeps only a code."""
    client = client or LineClient(credentials()[0])
    answered = 0
    for event in events:
        token = event.get("replyToken")
        if not token or event.get("mode") == "standby" or (event.get("source") or {}).get("type") != "user":
            continue
        try:
            message = _reply_to(event)
            if message is None:
                continue
            client.reply(token, message)
            answered += 1
        except (LineRefused, LineUnknown) as exc:
            logger.warning("LINE reply not delivered: %s", exc)
        except Exception:
            logger.exception("LINE reply failed")
    return answered


def check() -> str:
    state, client = _state(), LineClient(credentials()[0])
    try:
        connect_webhook(state, client, _notify)
    except (LineRefused, LineUnknown) as exc:
        logger.warning("LINE webhook not set: %s", exc)
    try:
        show_menu(state, client)
    except (LineRefused, LineUnknown) as exc:
        logger.warning("LINE menu not set: %s", exc)
    return run_day(state, client, load, todays, datetime.now(timezone.utc), _notify)


async def loop() -> None:
    if not credentials():
        return
    await asyncio.sleep(60)
    while True:
        try:
            result = await asyncio.to_thread(check)
            if result not in ("not due", "waiting for the reading"):
                logger.warning("LINE broadcast: %s", result)
            await beat("line")
        except Exception:
            await beat("line", False)
            logger.exception("LINE broadcast failed")
        await asyncio.sleep(CHECK_SECONDS)

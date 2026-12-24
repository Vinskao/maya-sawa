"""Weekly digest loop and webhook work. Off until LINE_CHANNEL_ACCESS_TOKEN and LINE_CHANNEL_SECRET are both set."""
import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import digest, menu, replies
from .client import LineClient, LineRefused, LineUnknown, text_message

logger = logging.getLogger(__name__)
TAIPEI = ZoneInfo("Asia/Taipei")
SEND_WEEKDAY, SEND_FROM, SEND_UNTIL = 5, 10, 18   # Saturday, Taiwan hours: after the U.S. week has closed
CHECK_SECONDS = 600
WEEK_KEY, SENT_COMPARISONS, WEBHOOK_KEY, WEBHOOK_ALERT = "line:week", "line:comparisons", "line:webhook", "line:webhook_off"
MENU_KEY = "line:menu"
WEBHOOK_URL = os.getenv("LINE_WEBHOOK_URL", "https://tymultiverse.cc/maya-sawa/line/webhook")


def credentials() -> tuple[str, str] | None:
    token, secret = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip(), os.getenv("LINE_CHANNEL_SECRET", "").strip()
    return (token, secret) if token and secret else None


def week_of(now: datetime) -> str:
    year, week, _ = now.astimezone(TAIPEI).isocalendar()
    return f"{year}-W{week:02d}"


def due(now: datetime, last_week: str | None) -> bool:
    local = now.astimezone(TAIPEI)
    return local.weekday() == SEND_WEEKDAY and SEND_FROM <= local.hour < SEND_UNTIL and last_week != week_of(now)


def run_week(state, client, load, now: datetime, notify) -> str:
    """Send this week's digest at most once. `load()` returns the material; returns what happened."""
    if not due(now, state.get(WEEK_KEY)):
        return "not due"
    week, local = week_of(now), now.astimezone(TAIPEI)
    sent = set(json.loads(state.get(SENT_COMPARISONS) or "[]"))
    material = load()
    comparison = digest.pick_comparison(material["comparisons"], sent, now)
    text = digest.build(digest.pick_stocks(material["stocks"], now), comparison, material["macro"], local)
    if text is None:
        state.set(WEEK_KEY, week)
        return "nothing new"
    try:
        friends, left = client.friends(f"{local - timedelta(days=1):%Y%m%d}"), client.remaining()
        if friends is not None and left is not None and friends > left:
            state.set(WEEK_KEY, week)
            notify("LINE 這週沒有發", f"好友 {friends} 人，本月免費則數只剩 {left} 則，發一篇會超過。下個月會自動恢復；要每週都發就得升級 LINE 方案。")
            return "over quota"
        # The key is the same for the whole week, so a repeat after a lost answer or a restart cannot reach friends twice.
        client.broadcast(text_message(text), str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://tymultiverse.cc/line/{week}")))
    except LineUnknown as exc:
        logger.warning("LINE digest: %s; trying again", exc)
        return "try again"
    except LineRefused as exc:
        state.set(WEEK_KEY, week)
        notify("LINE 這週沒有發出", f"LINE 拒絕了這篇訊息：{exc}")
        return "refused"
    state.set(WEEK_KEY, week)
    if comparison:
        state.set(SENT_COMPARISONS, json.dumps(sorted(sent | {comparison["id"]})))
    notify("LINE 每週精選已發出", text, "update")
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


def handle(events: list[dict], client=None) -> int:
    """Answer text messages and new friends. Nothing about the sender is stored or logged."""
    client = client or LineClient(credentials()[0])
    answered = 0
    for event in events:
        token, message = event.get("replyToken"), event.get("message") or {}
        if not token or event.get("mode") == "standby" or (event.get("source") or {}).get("type") != "user":
            continue
        try:
            if event.get("type") == "follow":
                text = replies.WELCOME
            elif event.get("type") == "message" and message.get("type") == "text":
                text = replies.answer(message.get("text", ""), names, read)
            else:
                continue
            client.reply(token, text_message(text, replies.CHOICES))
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
    return run_week(state, client, load, datetime.now(timezone.utc), _notify)


async def loop() -> None:
    if not credentials():
        return
    await asyncio.sleep(60)
    while True:
        try:
            result = await asyncio.to_thread(check)
            if result != "not due":
                logger.warning("LINE digest: %s", result)
        except Exception:
            logger.exception("LINE digest failed")
        await asyncio.sleep(CHECK_SECONDS)

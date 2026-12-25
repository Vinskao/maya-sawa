"""Reads the public data behind the data cards and stores new issues (docs/SHARE_CARDS.md).

Only sources that anybody can already read on the site. The followed Taiwan stocks are the published industry groups, the
cross-market sectors and the strong-stock list: never what the owner holds or trades, because a weekly post would give that away.
"""
import asyncio
import logging
from datetime import datetime, timedelta

from .share_cards import KINDS, TAIPEI
from .schedule_log import beat

logger = logging.getLogger(__name__)
HOURS = (6, 17, 21)      # Taipei: after the U.S. close, after the Taiwan close, after the margin figures
CLOSED_AT = 17           # a card about "today" waits until its market has closed and the exchange has published
MONTHS = 24


def coverage(groups, sectors, strong) -> dict[str, str]:
    """{code: name} of the Taiwan stocks the site follows in public."""
    found = {member["code"]: member["name"] for group in groups for member in group["members"] if member["market"] == "TW"}
    for sector in sectors:
        for member in sector["tw"]:
            found.setdefault(member["code"], member["name"])
    for row in strong:
        found.setdefault(row["symbol"], row["name"])
    return found


class Sources(dict):
    """Loads each source the first time a card asks for it, so one that is down only costs the cards that need it."""

    def __init__(self, now: datetime, macro: dict | None = None):
        super().__init__({"macro": macro} if macro else {})
        self.now, self.today = now, now.astimezone(TAIPEI).date()

    def __missing__(self, name):
        self[name] = value = getattr(self, f"_{name}")()
        return value

    def _macro(self):
        raise RuntimeError("macro data unavailable")

    def _sectors(self):
        from ..databases.sector_link_db import sector_link_db
        return sector_link_db.list()

    def _tw_watch(self):
        from ..databases.us_watch_db import tw_watch_db
        from .tw_watch import visible
        return visible(tw_watch_db.load())

    def _us_watch(self):
        from ..databases.us_watch_db import us_watch_db
        from .us_watch import visible
        return visible(us_watch_db.load())

    def _followed(self):
        from ..databases.market_industry_db import market_industry_db
        return coverage(market_industry_db.list_groups(), self["sectors"], self["tw_watch"])

    def _volumes(self):
        from .intraday_alerts import volume_history_for
        until = self.today + timedelta(days=1) if self.now.astimezone(TAIPEI).hour >= CLOSED_AT else self.today
        return [(code, name, volume_history_for(code, until)) for code, name in self["followed"].items()]

    def _institutional(self):
        from .institutional_total import recent_points
        return recent_points(self.today, 20)

    def _trend(self):
        from .trend_turn import load
        return load(self.today)

    def _macro_nodes(self):
        from ..databases.market_ai_analysis_db import market_ai_analysis_db
        return market_ai_analysis_db.list("macro-node")

    def _market_sizes(self):
        from ..databases.market_size_db import market_size_db
        return market_size_db.list_markets()

    def _revenues(self):
        from .market_fundamentals import market_fundamentals_service
        rows = []
        for code, name in self["followed"].items():
            monthly, _ = market_fundamentals_service.cached_official(code)
            rows += [{"code": code, "name": name, "period": row["period"], "yoyPercent": row["yoyPercent"], "revenue": row["revenue"]} for row in monthly[:1]]
        return rows

    def _conferences(self):
        from ..databases.investor_conference_db import investor_conference_db
        return [row for code in self["followed"] if code.isdigit() for row in investor_conference_db.for_code(code, 2)]

    def _insiders(self):
        from ..databases.insider_transfer_db import insider_transfer_db
        return [row for row in insider_transfer_db.latest_changes() if row["code"] in self["followed"]]

    def _claims(self):
        from ..databases.market_reports_db import market_reports_db
        return market_reports_db.list_claims()   # the 500 newest; the card keeps the last seven days


def finished(kind, card, now) -> bool:
    """False while the day an issue is named after is still trading: an issue cannot be corrected later."""
    local = now.astimezone(kind.zone)
    return card["issue"] != card["asOf"] or card["asOf"] < local.date().isoformat() or local.hour >= CLOSED_AT


def refresh(database, data, now) -> list[str]:
    """Builds every kind and stores the issues that are new. Trouble with one never blocks the others."""
    made = []
    for kind in KINDS:
        try:
            card = kind.build(data, now)
            if card and finished(kind, card, now) and database.save(card, now):
                made.append(kind.id)
        except Exception as exc:
            logger.warning("Share card %s skipped: %s: %s", kind.id, type(exc).__name__, exc)
    return made


async def refresh_now(database, now=None) -> list[str]:
    from .market_fundamentals import market_fundamentals_service
    from .market_macro import market_macro_service
    now = now or datetime.now(TAIPEI)
    try:
        macro = {item["code"]: item for item in (await market_macro_service.get(MONTHS))["indicators"]}
    except Exception:
        logger.warning("Macro data unavailable for the share cards", exc_info=True)
        macro = None
    try:
        await market_fundamentals_service.warm_monthly()
    except Exception as exc:
        logger.warning("Monthly revenue feeds unavailable for the share cards: %s", type(exc).__name__)
    return await asyncio.to_thread(refresh, database, Sources(now, macro), now)


async def loop():
    """Three times a day, and once shortly after a start."""
    from ..databases.market_dashboard_db import market_dashboard_db
    from ..databases.share_card_db import share_card_db
    if market_dashboard_db.engine is None:
        return
    await asyncio.sleep(420)   # let the pod finish starting and the macro cache fill
    done = None
    while True:
        now = datetime.now(TAIPEI)
        if done is None or (now.hour in HOURS and done != (now.date(), now.hour)):
            try:
                database = await asyncio.to_thread(share_card_db)
                logger.warning("Share cards made: %s", await refresh_now(database, now))
                await beat("share-cards")
            except Exception:
                await beat("share-cards", False)
                logger.exception("Share cards were not refreshed")
            done = (now.date(), now.hour)
        await asyncio.sleep(300)

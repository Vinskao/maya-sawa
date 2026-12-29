"""Which companies are ranked, their figures once a day, and what a visitor may see of it (docs/COMPANY_RANKING.md)."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime

from . import company_ranking as rules
from .market_price_targets import TAIPEI, YahooTargets, yahoo_symbols
from .schedule_log import beat

logger = logging.getLogger(__name__)
RUN_AT = (8, 50)          # Taipei: the US has closed, Taiwan has not opened
CHECK_SECONDS = 900
KEEP_DAYS = 7             # a company the source did not answer for keeps its last figures this long, with their own day
ENOUGH = .6               # below this share of answers the source is down: yesterday's ranking stays
LIMIT = 150
HOLDING, CUSTOM = "holding", "custom"
PRIVATE = {HOLDING, CUSTOM}
MODULES = "financialData,summaryDetail,earningsTrend,assetProfile,price"


def record_code(code: str, market: str) -> str:
    code, market = code.strip().upper(), market.strip().upper() or "TW"
    return code if market == "TW" else f"{code}-{market}"


def universe(industries: list[dict], tw: list[dict], us: list[dict], watched: list[dict], held: list[dict]) -> list[dict]:
    """Every tracked company once, with the lists it is on. Holdings come last: the public lists are what is compared."""
    found: dict[str, dict] = {}

    def add(code: str, market: str, name: str, where: str) -> None:
        key = record_code(code, market)
        one = found.setdefault(key, {"recordCode": key, "code": code.strip().upper(), "market": market.strip().upper() or "TW", "name": (name or code).strip().rstrip("*"), "lists": []})
        if where not in one["lists"]:
            one["lists"].append(where)

    for group in industries:
        for member in group["members"]:
            add(member["code"], member["market"], member["name"], group["id"])
    for where, market, rows in (("tw-watch", "TW", tw), ("us-watch", "US", us)):
        for row in rows:
            add(row["symbol"], market, row["name"], where)
    for row in watched:
        add(str(row["code"]), str(row.get("market") or "TW"), row.get("name") or "", "watch")
    for row in held:
        code = row.get("underlyingCode") or (row.get("code") if row.get("productType") == "stock" else None)
        if code:
            add(str(code), str(row.get("market") or "TW"), row.get("name") or "", CUSTOM if row.get("group") == "custom" else HOLDING)
    return [one for one in found.values() if yahoo_symbols(one["code"], one["market"])][:LIMIT]


def _english(one: dict, payload: dict, taiwan: dict[str, str]) -> str:
    price = (((payload.get("quoteSummary") or {}).get("result") or [None])[0] or {}).get("price") or {}
    return taiwan.get(one["recordCode"]) or price.get("longName") or price.get("shortName") or one["name"]


def collect(companies: list[dict], fetch, before: list[dict], today: date, english: dict[str, str] | None = None, pause: float = .25) -> list[dict]:
    old = {one["recordCode"]: one for one in before if (today - date.fromisoformat(one["day"])).days <= KEEP_DAYS}
    found, answered = [], 0
    for one in companies:
        figures, payload = None, {}
        try:
            for symbol in yahoo_symbols(one["code"], one["market"]):
                payload = fetch(symbol, MODULES)
                if (figures := rules.read_company(payload)) is not None:
                    break
        except Exception as exc:
            logger.warning("Figures of %s unavailable: %s", one["recordCode"], type(exc).__name__)
        time.sleep(pause)
        if figures is not None:
            answered += 1
            name_en = _english(one, payload, english or {})
            name = name_en if one["name"] == one["code"] else one["name"]     # a list that only knows the ticker
            found.append({**one, "name": name, "nameEn": name_en, "day": today.isoformat(), "figures": figures})
        elif one["recordCode"] in old:
            found.append({**old[one["recordCode"]], "lists": one["lists"]})
    if answered < ENOUGH * len(companies):
        raise RuntimeError(f"Only {answered} of {len(companies)} companies answered")
    return found


def view(snapshot: dict, everything: bool) -> dict:
    """The ranking. Visitors: only the public lists, and no word about what is held; the scores are the same for everybody."""
    public = {one["recordCode"] for one in snapshot["companies"] if set(one["lists"]) - PRIVATE}
    rows = rules.score(snapshot["companies"], public)
    if not everything:
        rows = [{**one, "lists": [name for name in one["lists"] if name not in PRIVATE]} for one in rows if one["recordCode"] in public]
    return {"day": snapshot["day"], "compared": len(public), "sectors": rules.SECTORS, "companies": rows}


class CompanyRanking:
    def __init__(self, database=None, lists=None, source=YahooTargets):
        self._database, self._lists, self._source = database, lists, source
        self._task: asyncio.Task | None = None

    @property
    def database(self):
        if self._database is None:
            from ..databases.company_ranking_db import default_db
            self._database = default_db()
        return self._database

    def read(self, everything: bool) -> dict | None:
        snapshot = self.database.latest()
        return view(snapshot, everything) if snapshot else None

    def due(self, now: datetime) -> bool:
        latest = self.database.latest()
        return latest is None or (latest["day"] < now.date().isoformat() and (now.hour, now.minute) >= RUN_AT)

    def refresh(self, now: datetime) -> int:
        from .english_names import english_names
        latest, source = self.database.latest(), self._source()
        try:
            names = english_names()
        except Exception:
            names = {}
        try:
            companies = collect((self._lists or tracked)(), source.fetch, latest["companies"] if latest else [], now.date(), names)
        finally:
            source.client.close()
        self.database.save(now.date(), companies)
        return len(companies)

    async def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def close(self):
        if self._task:
            self._task.cancel()
            self._task = None

    async def _loop(self):
        await asyncio.sleep(150)   # let the app settle first
        while True:
            now = datetime.now(TAIPEI)
            try:
                if await asyncio.to_thread(self.due, now):
                    logger.info("Company ranking: %s companies", await asyncio.to_thread(self.refresh, now))
                    await beat("company-ranking")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Company ranking failed")
                await beat("company-ranking", False)
            await asyncio.sleep(CHECK_SECONDS)


def tracked() -> list[dict]:
    """The lists as they are now; one that cannot be read is left out instead of stopping the ranking."""
    from ..databases.market_industry_db import market_industry_db
    from ..databases.market_watch_db import market_watch_db
    from ..databases.us_watch_db import tw_watch_db, us_watch_db
    from . import tw_watch, us_watch
    from .market_selection import current_selection

    def rows(read):
        try:
            return read()
        except Exception:
            logger.warning("A tracking list could not be read", exc_info=True)
            return []
    held = rows(lambda: current_selection()[1])
    codes = {str(item.get("code", "")).upper() for item in held if item.get("group") == "automatic"}
    return universe(rows(market_industry_db.list_groups), rows(lambda: tw_watch.visible(tw_watch_db.load())), rows(lambda: us_watch.visible(us_watch_db.load())),
                    rows(lambda: market_watch_db.current(None, codes)), held)


company_ranking = CompanyRanking()

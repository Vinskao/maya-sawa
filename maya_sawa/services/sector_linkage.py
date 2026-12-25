"""Cross-market sector linkage (docs/SECTOR_LINKAGE.md): when US names of a sector rose strongly in their last session
and Taiwan names of the same sector are rising today, send one priority Telegram message.

Owner, 2026-12-17: 「美股台股都要有分類…抓到某某美股的動態且他屬於電力，台股某某電力股也同漲，要重點通知我」.
Sectors and their members come from the API's table (databases/sector_link_db.py),
seeded from config/sector_links.json. Rules are pure (`find_links`, `last_move`);
`SectorLinkageMonitor` fetches Yahoo daily charts, claims the day once in AutomationStore and sends.
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import telegram_notify

logger = logging.getLogger(__name__)

TAIPEI = ZoneInfo("Asia/Taipei")
US_MIN_PCT = 3.0
TW_MIN_PCT = 3.0
POLL = timedelta(minutes=5)
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
CONFIG = Path(__file__).resolve().parents[2] / "config" / "sector_links.json"


def load_sectors(path: Path = CONFIG) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def last_move(payload: dict):
    """(date of the latest daily bar, its percent change from the bar before) from a Yahoo chart, or None."""
    try:
        result = payload["chart"]["result"][0]
        zone = ZoneInfo(result["meta"]["exchangeTimezoneName"])
        bars = [(stamp, close) for stamp, close in
                zip(result["timestamp"], result["indicators"]["quote"][0]["close"]) if close]
        (_, before), (stamp, now) = bars[-2:]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return datetime.fromtimestamp(stamp, zone).date(), round((now / before - 1) * 100, 1)


def find_links(sectors: list[dict], us_moves: dict, tw_moves: dict, held: set = frozenset()) -> list[dict]:
    """One alert per sector with at least one strong US name and one strong Taiwan name.
    Held stocks get a star, and sectors holding one come first."""
    alerts = []
    for sector in sectors:
        def star(code):
            return "★" if code in held else ""
        us = [(f"{star(m['symbol'])}{m['symbol']} {m['name']}", us_moves[m["symbol"]]) for m in sector["us"]
              if us_moves.get(m["symbol"], 0) >= US_MIN_PCT]
        tw = [(f"{star(m['code'])}{m['code']} {m['name']}", tw_moves[m["code"]]) for m in sector["tw"]
              if tw_moves.get(m["code"], 0) >= TW_MIN_PCT]
        if not us or not tw:
            continue
        def lines(rows):
            return "\n".join(f"　{label} {pct:+.1f}%" for label, pct in sorted(rows, key=lambda r: -r[1]))
        mine = any(label.startswith("★") for label, _ in us + tw)
        alerts.append({"telegram": "move_quiet", "sector": sector["id"], "held": mine, "title": f"重點：{sector['name']} 美股大漲、台股同步上漲",
                       "body": f"美股（上一交易日）\n{lines(us)}\n台股（今天盤中）\n{lines(tw)}"})
    return sorted(alerts, key=lambda a: not a["held"])


def compose(alerts: list[dict]) -> dict:
    """Sectors found in the same check go out as one message."""
    if len(alerts) == 1:
        return alerts[0]
    return {"telegram": "move_quiet", "title": f"重點：{len(alerts)} 個類股美股大漲、台股同步上漲",
            "body": "\n\n".join(f"{a['title']}\n{a['body']}" for a in alerts)}


def _held() -> set:
    from ..databases.market_dashboard_db import market_dashboard_db
    return {str(p.get("code", "")).upper() for p in market_dashboard_db.latest_auto()["positions"]
            if p.get("productType", "stock") == "stock"}


def _fetch(symbol: str, client: httpx.Client):
    response = client.get(CHART_URL.format(symbol=symbol), params={"range": "10d", "interval": "1d"})
    response.raise_for_status()
    return last_move(response.json())


def _send(alert: dict) -> bool:
    return bool(telegram_notify.send(alert["telegram"], alert["title"], alert["body"]).get("sent"))


class SectorLinkageMonitor:
    """Called after each quote refresh; polls at most every five minutes while Taipei trades."""

    def __init__(self, sectors=None, fetch=None, store=None, send=_send, load=None, held=_held):
        self._load, self._held = load, held
        self._sectors, self._fetch_one, self._store, self._send = sectors, fetch, store, send
        self._last: datetime | None = None
        self._sent: set = set()

    def _moves(self, symbols: list[str]) -> dict:
        def one(fetch):
            found = {}
            for symbol in symbols:
                try:
                    move = fetch(symbol)
                    if move:
                        found[symbol] = move
                except Exception as exc:
                    logger.warning("Sector linkage quote for %s unavailable: %s", symbol, type(exc).__name__)
            return found
        if self._fetch_one:
            return one(self._fetch_one)
        with httpx.Client(timeout=10, headers={"User-Agent": USER_AGENT}) as client:
            return one(lambda symbol: _fetch(symbol, client))

    def _current_sectors(self) -> list[dict]:
        if self._sectors is not None:
            return self._sectors
        if self._load is None:
            from ..databases.sector_link_db import sector_link_db
            self._load = sector_link_db.list
        try:
            return self._load()
        except Exception:
            logger.warning("Sector list unreadable; using the bundled one", exc_info=True)
            return load_sectors()

    def _claims(self):
        if self._store is False:
            return None
        if self._store is None:
            try:
                from .market_automation import automation_store
                store = automation_store()
                self._store = store if store.sessions else False  # no database: this process remembers by itself
            except Exception:
                logger.warning("Sector linkage cannot claim the day in the database", exc_info=True)
        return self._store or None

    async def check(self, now: datetime | None = None) -> list[dict]:
        now = (now or datetime.now(TAIPEI)).astimezone(TAIPEI)
        if now.weekday() >= 5 or not (9, 5) <= (now.hour, now.minute) <= (13, 30):
            return []
        if self._last and now - self._last < POLL:
            return []
        self._last = now
        sectors = await asyncio.to_thread(self._current_sectors)
        us_symbols = [m["symbol"] for s in sectors for m in s["us"]]
        tw_symbols = {m["yahoo"]: m["code"] for s in sectors for m in s["tw"]}
        raw = await asyncio.to_thread(self._moves, us_symbols + list(tw_symbols))
        today = now.date()
        # A US bar older than a long weekend is stale; a Taiwan bar must be today's.
        us = {s: raw[s][1] for s in us_symbols if s in raw and timedelta(0) <= today - raw[s][0] <= timedelta(days=4)}
        tw = {code: raw[y][1] for y, code in tw_symbols.items() if y in raw and raw[y][0] == today}
        try:
            held = await asyncio.to_thread(self._held)
        except Exception:
            logger.warning("Holdings unreadable; sector alert sent without stars", exc_info=True)
            held = set()
        claimed = []
        store = self._claims()
        for alert in find_links(sectors, us, tw, held):
            key = f"sector-linkage:{alert['sector']}"
            if (key, today) in self._sent:
                continue
            if store is not None and not await asyncio.to_thread(store.record, key, today, ""):
                self._sent.add((key, today))  # another pod, or this one before a restart, already sent it
                continue
            claimed.append(alert)
        if not claimed:
            return []
        delivered = await asyncio.to_thread(self._send, compose(claimed))
        for alert in claimed:
            key = f"sector-linkage:{alert['sector']}"
            if delivered:
                self._sent.add((key, today))
            elif store is not None:
                await asyncio.to_thread(store.release, key, today)
        return claimed if delivered else []


sector_linkage_monitor = SectorLinkageMonitor()

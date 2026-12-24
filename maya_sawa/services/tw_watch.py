"""Strong Taiwan stocks, market-wide (docs/TW_WATCH.md): the Taiwan side of the US watch list.

Owner, 2026-12-23: any Taiwan stock that is up about 4-5% or more should be announced like the US ones, holding or not, and
then follow the same short-term rules.

  find     every SCAN_EVERY while Taipei trades: Yahoo's most-traded and biggest-gainer rankings (top 100 of each
           board; the most traded alone stop near NT$1 billion), confirmed with TWSE prices.
  announce a company up STRONG_PCT or more on MIN_TURNOVER or more, once a day, all new ones in one Telegram message.
           Turnover is the filter because about 30-400 stocks a day pass 5% and most trade too little to act on.
  follow   the MAX_FOLLOWED most recently strong (then most traded) use the intraday alert rules (another 3 points, a 5-point
           pullback or bounce) until TTL_DAYS after they were last strong.
  skip     holdings, custom and watch symbols: their own intraday alerts already cover them.

`update` and `message` are pure; `TwWatchMonitor` fetches, stores and sends.
"""
import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta

import httpx

from .intraday_alerts import TAIPEI, USER_AGENT, in_trading_hours

logger = logging.getLogger(__name__)

STRONG_PCT = 5.0
RANKING_MARGIN = 1.0  # the ranking can lag, so stocks this much below the line are also checked against exchange prices
MIN_TURNOVER = 5e8  # NT$
TTL_DAYS = 10
MAX_FOLLOWED = 25
LISTED = 20  # full lines in one message; the rest are named briefly
SCAN_EVERY = timedelta(minutes=15)
FOLLOW_EVERY = timedelta(minutes=2)
RANKING_URL = "https://tw.stock.yahoo.com/rank/{kind}"
COMPANY = re.compile(r"[1-9]\d{3}")  # leaves out funds (00xx) and warrants


def _number(text) -> float | None:
    try:
        return float(re.sub(r"[,%+]", "", str(text)))
    except ValueError:
        return None


def parse_ranking(page: str) -> tuple[str | None, list[dict]]:
    """The ranking embedded in Yahoo's page -> (its day, [{symbol, name, pct, price, turnover}])."""
    start, stamp = page.find('"list":[{"change"'), re.search(r'"rankTime":"(\d{4}-\d\d-\d\d)', page)
    if start < 0 or not stamp:
        return None, []
    try:
        items, _ = json.JSONDecoder().raw_decode(page, start + len('"list":'))
    except ValueError:
        return None, []
    rows = []
    for item in items:
        pct, price, thousands = (_number(item.get(key)) for key in ("changePercent", "price", "turnoverK"))
        if None not in (pct, price, thousands):
            rows.append({"symbol": str(item.get("symbol") or "").split(".")[0], "name": item.get("name") or "", "pct": pct,
                         "price": price, "turnover": thousands * 1000})
    return stamp.group(1), rows


# ---- the list (pure) ----

def _day(now: datetime) -> str:
    return now.astimezone(TAIPEI).date().isoformat()


def followed(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row["followed"]]


def update(rows: list[dict], movers: list[dict], covered: set[str], now: datetime) -> tuple[list[dict], list[dict]]:
    """Apply one scan. Returns (new list, movers to announce). Unfollowed rows stay for the day so nothing is announced twice."""
    today = _day(now)
    first = (now.astimezone(TAIPEI).date() - timedelta(days=TTL_DAYS)).isoformat()
    out = {row["symbol"]: dict(row) for row in rows if row["lastStrong"] == today or (row["followed"] and row["lastStrong"] >= first)}
    fresh = []
    for item in movers:
        code = item["symbol"]
        if not COMPANY.fullmatch(code) or code in covered or item["pct"] < STRONG_PCT or item["turnover"] < MIN_TURNOVER:
            continue
        if code not in out:
            out[code] = {"symbol": code, "name": item["name"], "addedAt": now.isoformat()}
            fresh.append(item)
        out[code].update(lastStrong=today, pct=item["pct"], turnover=item["turnover"])
    ranked = sorted(out.values(), key=lambda row: (row["lastStrong"], row["turnover"]), reverse=True)
    for index, row in enumerate(ranked):
        row["followed"] = index < MAX_FOLLOWED
    return [row for row in ranked if row["followed"] or row["lastStrong"] == today], fresh


def message(movers: list[dict]) -> tuple[str, str]:
    ranked = sorted(movers, key=lambda item: item["turnover"], reverse=True)
    brief = [f"{item['symbol']} {item['name']} {item['pct']:+.1f}%" for item in ranked]
    title = f"台股漲多：{brief[0]}" if len(ranked) == 1 else f"台股漲多：{len(ranked)} 檔漲超過 {STRONG_PCT:g}%"
    lines = [f"{text}｜{item['price']:g} 元｜成交 {item['turnover'] / 1e8:.0f} 億" for text, item in zip(brief[:LISTED], ranked)]
    rest = brief[LISTED:]
    if rest:
        lines.append(f"另有 {len(rest)} 檔：" + "、".join(rest[:40]) + ("…" if len(rest) > 40 else ""))
    lines.append(f"成交較大的 {MAX_FOLLOWED} 檔接下來 {TTL_DAYS} 天會盯短線：再漲 3 個百分點、自高點回落或自低點反彈 5 個百分點時通知。")
    return title, "\n".join(lines)


def visible(rows: list[dict]) -> list[dict]:
    return [{**row, "expiresAt": (date.fromisoformat(row["lastStrong"]) + timedelta(days=TTL_DAYS)).isoformat()} for row in followed(rows)]


# ---- fetching and sending ----

def _read_page(client: httpx.Client, kind: str, exchange: str) -> tuple[str | None, list[dict]]:
    response = client.get(RANKING_URL.format(kind=kind), params={"exchange": exchange})
    response.raise_for_status()
    return parse_ranking(response.text)


def fetch_ranking(today: date, read=_read_page) -> list[dict]:
    """The 100 most traded stocks and 100 biggest gainers of each board. A page from another day (a holiday) or one that fails is left out."""
    rows = {}
    with httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}) as client:
        for kind, exchange in ((k, e) for k in ("turnover", "change-up") for e in ("TAI", "TWO")):
            try:
                day, found = read(client, kind, exchange)
                if day is None:
                    logger.warning("Taiwan ranking %s (%s) could not be read: the page changed", kind, exchange)
                elif day == today.isoformat():
                    rows.update({row["symbol"]: row for row in found})
            except Exception as exc:
                logger.warning("Taiwan ranking %s (%s) unavailable: %s", kind, exchange, type(exc).__name__)
    return list(rows.values())


def in_scan_hours(now: datetime) -> bool:
    """The session plus ten minutes, so stocks that pass the line in the closing auction are included."""
    local = now.astimezone(TAIPEI)
    return local.weekday() < 5 and (9, 0) <= (local.hour, local.minute) <= (13, 40)


class TwWatchMonitor:
    """Called from the quote refresh loop with the codes the personal alerts already cover."""

    def __init__(self, db=None, send=None, ranking=fetch_ranking, quotes=None, alerts=None):
        self._db, self._send, self._ranking, self._quotes, self._alerts = db, send, ranking, quotes, alerts
        self._last_scan: datetime | None = None
        self._last_follow: datetime | None = None

    def _wire(self) -> None:
        if self._db is None:
            from ..databases.us_watch_db import tw_watch_db
            self._db = tw_watch_db
        if self._send is None:
            from .telegram_notify import send
            self._send = send
        if self._quotes is None:
            from .twse_quotes import fetch_taiwan_quotes
            self._quotes = fetch_taiwan_quotes
        if self._alerts is None:
            from .intraday_alerts import intraday_alert_monitor
            self._alerts = intraday_alert_monitor

    def _live(self, codes: list[str], today: str) -> dict[str, dict]:
        rows = self._quotes([{"code": code, "productType": "stock"} for code in codes]) if codes else []
        return {row["symbol"]: row for row in rows if row["productType"] == "stock" and row["timestamp"][:10] == today}

    def _scan(self, covered: set[str], now: datetime) -> list[dict]:
        movers = [item for item in self._ranking(now.astimezone(TAIPEI).date())
                  if item["pct"] >= STRONG_PCT - RANKING_MARGIN and COMPANY.fullmatch(item["symbol"]) and item["symbol"] not in covered]
        live = self._live([item["symbol"] for item in movers], _day(now))
        movers = [{**item, "pct": live[item["symbol"]]["changePercent"], "price": live[item["symbol"]]["close"]}
                  if item["symbol"] in live else item for item in movers]
        rows, fresh = update(self._db.load(), movers, covered, now)
        if fresh and not self._send("move_quiet", *message(fresh)).get("sent"):
            logger.warning("Taiwan strong-stock message failed; the next scan sends it again")
            return []
        self._db.save(rows)
        return fresh

    def _follow_quotes(self, covered: set[str], now: datetime) -> list[dict]:
        rows = [row for row in followed(self._db.load()) if row["symbol"] not in covered]
        live = self._live([row["symbol"] for row in rows], _day(now))
        return [{**live[row["symbol"]], "priceOnly": True,
                 "context": f"追蹤原因：台股漲多（{int(row['lastStrong'][5:7])}/{int(row['lastStrong'][8:])} {row['pct']:+.1f}%）"}
                for row in rows if row["symbol"] in live]

    async def refresh(self, covered: set[str], now: datetime | None = None) -> list[dict]:
        now = now or datetime.now(TAIPEI)
        if not in_scan_hours(now):
            return []
        self._wire()
        fresh = []
        if not self._last_scan or now - self._last_scan >= SCAN_EVERY:
            self._last_scan = now
            fresh = await asyncio.to_thread(self._scan, covered, now)
            for item in fresh:  # the announcement counts as today's 5% alert
                await self._alerts.mark_alerted(item["symbol"], item["pct"], now)
        if in_trading_hours(now, "TW") and (not self._last_follow or now - self._last_follow >= FOLLOW_EVERY):
            self._last_follow = now
            quotes = await asyncio.to_thread(self._follow_quotes, covered, now)
            if quotes:
                await self._alerts.check(quotes, now)
        return fresh


tw_watch_monitor = TwWatchMonitor()

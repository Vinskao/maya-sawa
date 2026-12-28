"""Second source for prices that otherwise hang on one provider (docs/DATA_SOURCES.md).

- Overseas holdings: IBKR quotes stop whenever the gateway is logged out, so Yahoo fills in the quote and daily bars.
- Index levels (Nasdaq, SOX, S&P 500, Nikkei): refreshed during the session; Yahoo first, FRED's daily closes when Yahoo fails.
- Stocks named in recent research reports: a year of daily bars each, so topic technicals never depend on who holds them;
  Taiwan stocks fall back to FinMind.
- Stocks members hold (services/member_assets.py) and exchange rates to TWD: once after each close.
Everything is stored in maya_sawa_price_bars; page reads never call a provider.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import httpx

from .intraday_alerts import CHART_URL, USER_AGENT
from .schedule_log import beat

logger = logging.getLogger(__name__)

ZONES = {"US": "America/New_York", "JP": "Asia/Tokyo", "KR": "Asia/Seoul", "HK": "Asia/Hong_Kong", "TW": "Asia/Taipei", "FX": "Asia/Taipei"}
OPENS = {"US": (9, 30), "JP": (9, 0), "KR": (9, 0), "HK": (9, 30), "TW": (9, 0), "FX": (9, 0)}
CLOSES = {"US": (16, 0), "JP": (15, 30), "KR": (15, 30), "HK": (16, 0), "TW": (13, 30), "FX": (16, 0)}   # local close
SUFFIXES = {"US": [""], "JP": [".T"], "KR": [".KS", ".KQ"], "HK": [".HK"], "TW": [".TW", ".TWO"],
            "FX": ["TWD=X"]}   # FX:USD is one dollar in TWD, for members' own assets
# code in the macro series -> (market, Yahoo symbol, FRED series with the same index)
INDICES = {"US_NASDAQ": ("US", "^IXIC", "NASDAQCOM"), "US_SOX": ("US", "^SOX", "NASDAQSOX"),
           "US_SP500": ("US", "^GSPC", "SP500"), "JP_NIKKEI": ("JP", "^N225", "NIKKEI225"),
           "TAIEX": ("TW", "^TWII", None)}   # no FRED series; FinMind knows it as TAIEX (portfolio_beta.py)
LIVE_SECONDS, RETRY_SECONDS = 9 * 60, 6 * 3600   # held stocks and indices in session; a failed report stock
SETTLE = timedelta(minutes=20)                   # the final print arrives a little after the close
PAUSE_SECONDS = 1.5                              # between requests, to stay polite to a free source
PRIVATE = {"ANT"}                                # company names in reports that look like a US ticker
MAX_PER_ROUND = 25                               # a first fill of ~100 stocks spreads over a few rounds


def last_close(market: str, now: datetime) -> datetime:
    """The most recent weekday close of a market, in UTC. Holidays only cost one extra request."""
    local = now.astimezone(ZoneInfo(ZONES[market]))
    close = local.replace(hour=CLOSES[market][0], minute=CLOSES[market][1], second=0, microsecond=0)
    while close > local or close.weekday() > 4:
        close -= timedelta(days=1)
    return close.astimezone(timezone.utc)


def is_due(market: str, live: bool, fetched_at: datetime | None, now: datetime) -> bool:
    """Every few minutes in session for holdings and indices; otherwise once after each close."""
    if fetched_at is None:
        return True
    local = now.astimezone(ZoneInfo(ZONES[market]))
    if live and local.weekday() < 5 and OPENS[market] <= (local.hour, local.minute) <= CLOSES[market]:
        return (now - fetched_at).total_seconds() >= LIVE_SECONDS
    return now >= last_close(market, now) + SETTLE > fetched_at


def parse_chart(payload: dict, market: str) -> dict:
    """Yahoo daily chart -> {bars, quote}. A session whose bar has no close yet takes the last traded price."""
    result = payload["chart"]["result"][0]
    zone, meta = ZoneInfo(ZONES[market]), result.get("meta") or {}
    raw = (result.get("indicators", {}).get("quote") or [{}])[0]
    price, stamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    traded = datetime.fromtimestamp(stamp, zone) if stamp else None
    bars = {}
    for i, at in enumerate(result.get("timestamp") or []):
        day = datetime.fromtimestamp(at, zone).date().isoformat()
        values = {key: (raw.get(key) or [])[i] if i < len(raw.get(key) or []) else None for key in ("open", "high", "low", "close", "volume")}
        if not values["close"] and price and traded and traded.date().isoformat() == day:
            values["close"] = price
        if values["close"]:
            values.update({key: values[key] or values["close"] for key in ("open", "high", "low")})
            bars[day] = {"date": day, **{k: round(v, 4) if isinstance(v, float) else v for k, v in values.items()}}
    rows = [bars[day] for day in sorted(bars)]
    if not rows:
        raise ValueError("no bars")
    quote = None
    if price and traded:
        before = [row["close"] for row in rows if row["date"] < traded.date().isoformat()]
        change = price - before[-1] if before else None
        today = bars.get(traded.date().isoformat()) or {}
        quote = {"close": price, "timestamp": traded.astimezone(timezone.utc).isoformat(), "currency": meta.get("currency"),
                 "change": round(change, 4) if change is not None else None,
                 "changePercent": round(change / before[-1] * 100, 2) if before else None,
                 "open": today.get("open"), "high": today.get("high"), "low": today.get("low"), "volume": today.get("volume")}
    return {"bars": rows, "quote": quote}


def parse_fred(observations: list[dict]) -> dict:
    rows = [{"date": row["date"], "close": float(row["value"])} for row in observations if str(row.get("value") or ".") != "."]
    if not rows:
        raise ValueError("no observations")
    return {"bars": sorted(rows, key=lambda row: row["date"]), "quote": None}


def parse_finmind(rows: list[dict]) -> dict:
    bars = [{"date": r["date"], "open": r["open"], "high": r["max"], "low": r["min"], "close": r["close"], "volume": r["Trading_Volume"]}
            for r in rows if r.get("close")]
    if not bars:
        raise ValueError("no rows")
    return {"bars": sorted(bars, key=lambda row: row["date"]), "quote": None}


def _get(url: str, params: dict | None = None) -> dict:
    response = httpx.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=12)
    response.raise_for_status()
    return response.json()


def fetch(market: str, code: str, get=_get, today: date | None = None) -> tuple[str, dict]:
    """(source, {bars, quote}) from the first source that answers; raises when none does."""
    since = ((today or date.today()) - timedelta(days=370)).isoformat()
    index = INDICES.get(code)
    symbols = [index[1]] if index else [code.replace(".", "-") + suffix for suffix in SUFFIXES[market]]
    error: Exception = ValueError("no source")
    for symbol in symbols:
        try:
            return "Yahoo Finance", parse_chart(get(CHART_URL.format(symbol=urllib.parse.quote(symbol)), {"range": "1y", "interval": "1d"}), market)
        except Exception as exc:
            error = exc
    try:
        if index and index[2] and os.getenv("FRED_API_KEY"):
            rows = get("https://api.stlouisfed.org/fred/series/observations", {"series_id": index[2], "file_type": "json",
                       "observation_start": since, "api_key": os.environ["FRED_API_KEY"].strip()})
            return "FRED", parse_fred(rows.get("observations") or [])
        if market == "TW":
            rows = get("https://api.finmindtrade.com/api/v4/data", {"dataset": "TaiwanStockPrice", "data_id": code, "start_date": since})
            return "FinMind", parse_finmind(rows.get("data") or [])
    except Exception as exc:
        error = exc
    # The FRED URL carries the key, so only the error type travels on.
    raise RuntimeError(f"no price source for {market}:{code} ({type(error).__name__})")


def report_instruments(codes) -> set[tuple[str, str]]:
    """Same identity rule as the site's topic ranking: 2330 is Taiwan, NVDA is the US, others carry their market (6857-JP)."""
    found = set()
    for value in codes:
        symbol = str(value).strip().upper()
        tagged = re.fullmatch(r"([A-Z0-9.]{1,12})-(TW|US|JP|KR|HK)", symbol)
        if tagged:
            found.add((tagged[2], tagged[1]))
        elif re.fullmatch(r"\d{4}", symbol):
            found.add(("TW", symbol))
        elif re.fullmatch(r"[A-Z]{1,5}", symbol) and symbol not in PRIVATE:
            found.add(("US", symbol))
    return found


def newer_quote(current: dict | None, stored: dict | None, item: dict) -> dict | None:
    """The stored free quote, shaped like a dashboard quote, only when it is newer than the broker's."""
    quote = (stored or {}).get("quote")
    if not quote:
        return current
    try:
        if current and datetime.fromisoformat(str(current["timestamp"]).replace("Z", "+00:00")) >= datetime.fromisoformat(quote["timestamp"]):
            return current
    except (KeyError, TypeError, ValueError):
        pass
    name = (current or {}).get("name") or item.get("name") or item["code"]
    return {"symbol": item["code"], "name": name, "productType": "stock", "priceType": "last", "availability": None, **quote,
            "fetchedAt": stored["fetchedAt"], "quoteSource": stored["source"], "priceBasis": "marketData"}


def merge_daily(broker: list[dict], stored: dict | None) -> list[dict]:
    """Broker bars win; the free source fills the days the broker never delivered. When the two disagree on their last
    common day (a split while the gateway was logged out), only the free source's adjusted bars are consistent."""
    days = {bar["date"]: {**bar, "source": stored["source"]} for bar in (stored or {}).get("bars") or []}
    common = [bar for bar in broker if bar["date"] in days]
    if common and abs(common[-1]["close"] / days[common[-1]["date"]]["close"] - 1) > .05:
        return [days[day] for day in sorted(days)]
    days.update({bar["date"]: bar for bar in broker})
    return [days[day] for day in sorted(days)]


class PriceFallback:
    def __init__(self, db=None, fetcher=fetch, pause: float = PAUSE_SECONDS):
        self._db, self.fetcher, self.pause = db, fetcher, pause
        self._failed: dict[tuple[str, str], float] = {}

    @property
    def db(self):
        if self._db is None:
            from ..databases.market_dashboard_db import market_dashboard_db
            from ..databases.price_bars_db import PriceBarsDatabase
            self._db = PriceBarsDatabase(market_dashboard_db.engine)
        return self._db

    def read(self, items: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
        try:
            return self.db.read(items)
        except Exception:
            logger.exception("Stored price bars unavailable")
            return {}

    def refresh(self, held: set[tuple[str, str]], reported: set[tuple[str, str]], now: datetime | None = None) -> dict:
        """One round: indices and holdings first, then report stocks. One failing instrument never stops the others."""
        now = now or datetime.now(timezone.utc)
        fetched = self.db.fetched()
        live = {(market, code) for code, (market, *_rest) in INDICES.items()} | held
        order = sorted(live) + sorted(reported - live, key=lambda key: fetched.get(key) or datetime.min.replace(tzinfo=timezone.utc))
        counts = {"saved": 0, "failed": 0}
        for key in order:
            if counts["saved"] + counts["failed"] >= MAX_PER_ROUND:
                break
            if key[0] not in SUFFIXES or not is_due(key[0], key in live, fetched.get(key), now):
                continue
            if time.monotonic() < self._failed.get(key, 0):
                continue
            try:
                source, payload = self.fetcher(*key)
                self.db.save(*key, source, payload)
                counts["saved"] += 1
            except Exception as exc:
                self._failed[key] = time.monotonic() + (LIVE_SECONDS if key in live else RETRY_SECONDS)
                counts["failed"] += 1
                logger.warning("Fallback price %s:%s unavailable: %s", *key, str(exc)[:80])
            time.sleep(self.pause)
        return counts


@lru_cache(maxsize=1)
def get_price_fallback() -> PriceFallback:
    return PriceFallback()


def tracked() -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """(overseas holdings, stocks named in public reports, however old, and every company in a peer comparison)."""
    from ..databases.market_dashboard_db import market_dashboard_db
    from ..databases.market_reports_db import market_reports_db
    held = {(str(item.get("market") or "TW").upper(), str(item["code"]).upper()) for item in market_dashboard_db.latest_auto().get("positions", [])
            if item.get("productType") == "stock" and str(item.get("market") or "TW").upper() in SUFFIXES.keys() - {"TW"}}
    reported = report_instruments(market_reports_db.report_codes())
    try:
        # Taiwan shares held, and the shares behind stock futures: portfolio_beta.py needs a year of each.
        from .market_selection import current_selection, stock_code
        reported |= {("TW", code) for item in current_selection()[1] if (code := stock_code(item))}
    except Exception:
        logger.exception("Held Taiwan stocks unavailable for price collection")
    try:
        from .peer_comparison import comparison_instruments
        reported |= comparison_instruments()
    except Exception:
        logger.exception("Compared companies unavailable for price collection")
    try:
        from .member_assets import CURRENCIES, get_member_assets_db
        own = get_member_assets_db().instruments()
        # Every listed currency, not only the used ones: a member's first dollar then has a rate at once.
        reported |= own | {("FX", code) for code in CURRENCIES if code != "TWD"}
    except Exception as exc:
        logger.warning("Members' instruments unavailable for price collection: %s", type(exc).__name__)
    return held, reported


async def price_fallback_loop():
    await asyncio.sleep(90)   # let the pod finish starting
    while True:
        try:
            held, reported = await asyncio.to_thread(tracked)
            counts = await asyncio.to_thread(get_price_fallback().refresh, held, reported)
            if any(counts.values()):
                logger.info("Fallback prices: %s", counts)
            await beat("prices-backup")
        except Exception:
            await beat("prices-backup", False)
            logger.exception("Fallback price round failed")
        await asyncio.sleep(120)

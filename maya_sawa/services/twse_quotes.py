"""Taiwan quotes from the TWSE intraday endpoint (mis.twse.com.tw), in the stored-quote shape.

Used while Shioaji polling is off (SHIOAJI_QUOTE_POLL_ENABLED). The rows go through the same PostgreSQL/Redis path,
so every page keeps reading the database. The owner accepts at most 20 minutes of delay on screen: this source is
about a minute behind, collected every 10 minutes (docs/HOME_MARKET_CACHE.md). Yahoo is 20 minutes behind for
Taiwan, so it must not be used here. Futures come from the broker (shioaji_market).
"""
import json
import logging
from datetime import datetime, timezone

import httpx

from .intraday_alerts import INDEX_CODE, INDEX_NAME, TAIPEI, USER_AGENT

logger = logging.getLogger(__name__)
INTERVAL_SECONDS = 10 * 60
URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
CHUNK = 80  # channels per request


def collecting(now: datetime) -> bool:
    """Weekdays 09:00-14:00 Taipei: the session, plus time for the closing price to settle."""
    local = now.astimezone(TAIPEI)
    return local.weekday() < 5 and (9, 0) <= (local.hour, local.minute) <= (14, 0)


def _number(text) -> float | None:
    try:
        value = float(str(text).split("_")[0])
    except ValueError:
        return None
    return value if value > 0 else None


def _quote(row: dict) -> dict | None:
    code = row.get("c") or ""
    # "z" is "-" when nothing traded in the source's last five-second window: take the best bid, then ask.
    price = _number(row.get("z")) or _number(row.get("b")) or _number(row.get("a"))
    previous = _number(row.get("y"))
    if not code or not price or not previous:
        return None
    try:
        stamp = datetime.strptime(f"{row['d']} {row['t']}", "%Y%m%d %H:%M:%S").replace(tzinfo=TAIPEI)
    except (KeyError, ValueError):
        return None
    index = code == "t00"
    lots = _number(row.get("v"))
    return {"symbol": INDEX_CODE.upper() if index else code.upper(), "name": INDEX_NAME if index else row.get("n") or "",
            "productType": "index" if index else "stock", "close": price,
            "open": _number(row.get("o")) or 0.0, "high": _number(row.get("h")) or 0.0, "low": _number(row.get("l")) or 0.0,
            "change": round(price - previous, 2), "changePercent": round((price / previous - 1) * 100, 2),
            "volumeShares": None if index or not lots else int(lots * 1000), "timestamp": stamp.isoformat(),
            "fetchedAt": datetime.now(timezone.utc).isoformat(), "source": "TWSE MIS"}


def fetch_taiwan_quotes(instruments: list[dict], client=None) -> list[dict]:
    """Every listed/OTC stock in `instruments`, plus the TAIEX. Each code is asked on both boards; one answers."""
    codes = dict.fromkeys(str(row["code"]) for row in instruments if row.get("productType") == "stock" and row.get("code"))
    channels = ["tse_t00.tw"] + [f"{board}_{code}.tw" for code in codes for board in ("tse", "otc")]
    own = client is None
    client = client or httpx.Client(timeout=10, headers={"User-Agent": USER_AGENT})
    rows = []
    try:
        for start in range(0, len(channels), CHUNK):
            try:
                response = client.get(URL, params={"ex_ch": "|".join(channels[start:start + CHUNK]), "json": "1", "delay": "0"})
                response.raise_for_status()
                found = json.loads(response.content.decode("utf-8", "replace")).get("msgArray") or []
            except (httpx.HTTPError, ValueError):
                logger.warning("TWSE intraday quotes unavailable", exc_info=True)
                continue
            rows += [quote for quote in map(_quote, found) if quote]
    finally:
        if own:
            client.close()
    return rows

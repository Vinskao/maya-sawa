"""Futures quotes from the exchange's own page (mis.taifex.com.tw), in the stored-quote shape.

Used while Shioaji polling is off, next to twse_quotes: TXF (the front month) and every held contract, in both the day
session (08:45-13:45) and the night session (15:00-05:00). The rows go through the same PostgreSQL/Redis path, so pages
keep reading the database. Rules: docs/MARKET_STATUS.md, tests/market/test_taifex_quotes.py.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx

from .intraday_alerts import TAIPEI, USER_AGENT

logger = logging.getLogger(__name__)
BASE = "https://mis.taifex.com.tw/futures/api/"
_MONTHS = "ABCDEFGHIJKL"
_CONTRACT = re.compile(r"([A-Z0-9]{3})([A-L])(\d)")


def session(now: datetime) -> str | None:
    """"0" day, "1" night, None when closed. Each runs 15 minutes past its close so the last price is stored."""
    local = now.astimezone(TAIPEI)
    clock, day = (local.hour, local.minute), local.weekday()
    if day < 5 and (8, 45) <= clock <= (14, 0):
        return "0"
    if (day < 5 and clock >= (15, 0)) or (1 <= day <= 5 and clock <= (5, 15)):  # Friday's night ends on Saturday
        return "1"
    return None


def _number(text) -> float:
    try:
        return float(str(text))
    except ValueError:
        return 0.0


def _delivery_month(code: str, now: datetime) -> str | None:
    match = _CONTRACT.fullmatch(code)
    if not match:
        return None
    year = next(y for y in range(now.year, now.year + 10) if y % 10 == int(match[3]))
    return f"{year}{_MONTHS.index(match[2]) + 1:02d}"


def _quote(row: dict, now: datetime) -> dict | None:
    code = str(row.get("SymbolID") or "").partition("-")[0].upper()
    price, previous = _number(row.get("CLastPrice")), _number(row.get("CRefPrice"))
    if not _CONTRACT.fullmatch(code) or price <= 0 or previous <= 0:
        return None
    try:
        stamp = datetime.strptime(f"{row['CDate']} {row['CTime']}", "%Y%m%d %H%M%S").replace(tzinfo=TAIPEI)
    except (KeyError, ValueError):
        return None
    # The night session keeps the date it opened on; trades after midnight belong to the next calendar day.
    if str(row["SymbolID"]).endswith("-M") and stamp.hour < 12:
        stamp += timedelta(days=1)
    quote = {"symbol": code, "name": row.get("DispCName") or "", "productType": "futures",
             "deliveryMonth": _delivery_month(code, now), "close": price, "open": _number(row.get("COpenPrice")),
             "high": _number(row.get("CHighPrice")), "low": _number(row.get("CLowPrice")),
             "change": round(price - previous, 2), "changePercent": round((price / previous - 1) * 100, 2),
             "volume": int(_number(row.get("CTotalVolume"))), "volumeShares": None, "timestamp": stamp.isoformat(),
             "fetchedAt": datetime.now(timezone.utc).isoformat(), "source": "TAIFEX MIS"}
    if row.get("SpotID"):  # a stock future keeps pointing at its stock: charts and chips use it
        quote["underlyingCode"] = str(row["SpotID"])
    return quote


def fetch_futures_quotes(instruments: list[dict], now: datetime, client=None) -> list[dict]:
    """TXF's front month (also stored under the TXF alias) and every held contract, for the session open at `now`."""
    market = session(now)
    if market is None:
        return []
    own, client = client is None, client or httpx.Client(timeout=10, headers={"User-Agent": USER_AGENT})

    def rows(path: str, body: dict) -> list[dict]:
        response = client.post(BASE + path, json=body)
        response.raise_for_status()
        return (response.json().get("RtData") or {}).get("QuoteList") or []
    try:
        listed = [quote for row in rows("getQuoteList", {
            "MarketType": market, "SymbolType": "F", "KindID": "1", "CID": "TXF", "ExpireMonth": "", "RowSize": "全部",
            "PageNo": "", "SortColumn": "", "AscDesc": "A"}) if (quote := _quote(row, now))]
        front = min(listed, key=lambda quote: quote["deliveryMonth"], default=None)
        found = {front["symbol"]: {**front, "snapshotKey": "TXF"}} if front else {}
        # Most stock futures have no night session: at night also ask for the day session, and keep the newer price.
        suffixes = ("-F",) if market == "0" else ("-M", "-F")
        held = sorted({str(item.get("code") or "").upper() for item in instruments if item.get("productType") == "futures"})
        wanted = [code + suffix for code in held if _CONTRACT.fullmatch(code) and code not in found for suffix in suffixes]
        if wanted:
            for row in rows("getQuoteDetail", {"SymbolID": wanted}):
                quote = _quote(row, now)
                if quote and quote["timestamp"] > found.get(quote["symbol"], {}).get("timestamp", ""):
                    found[quote["symbol"]] = quote
        return list(found.values())
    except (httpx.HTTPError, ValueError, AttributeError):
        logger.warning("TAIFEX quotes unavailable", exc_info=True)
        return []
    finally:
        if own:
            client.close()

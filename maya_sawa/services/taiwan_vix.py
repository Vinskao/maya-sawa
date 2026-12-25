"""Taiwan VIX estimated from the exchange's open data: pure arithmetic, no I/O (docs/VOLATILITY_CHARTS.md).

The exchange publishes its own index only on its website, which refuses programs since 2026-12-25. This is the same
Cboe formula on the daily settlement prices of the two monthly TAIEX option contracts, so it is an estimate: the exchange
uses the bid and ask of the last minute. Checked against the official closes in tests/market/macro/test_taiwan_vix.py.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta
from typing import Iterable

from .futures_roll import _number, third_wednesday

OFFICIAL_UNTIL = date(2026, 12, 24)   # the last close taken from the exchange itself; later days are estimates
RATE = 0.02                      # a flat rate: at 30 days it moves the result by hundredths
LEAST_PRICE = 0.1                # the smallest quote; anything at or below it carries no information
ROLL_TRADING_DAYS = 2            # the exchange drops the near month when two trading days are left
CLOSE, SETTLES = time(13, 45), time(13, 30)
PUBLISHED = time(18, 0)
THIRTY_DAYS = 30 / 365

Book = dict[str, dict[float, dict[str, float]]]          # {YYYYMM: {strike: {"C": price, "P": price}}}


def settlement_books(rows: Iterable[dict]) -> tuple[date | None, Book]:
    """Open data DailyMarketReportOpt: the trading day and every monthly TXO contract's settlement prices."""
    day, books = None, {}
    for row in rows:
        month = str(row.get("ContractMonth(Week)") or "").strip()
        if row.get("Contract") != "TXO" or row.get("TradingSession") != "一般" or not re.fullmatch(r"\d{6}", month):
            continue
        strike, price = _number(row.get("StrikePrice")), _number(row.get("SettlementPrice"))
        side = {"買權": "C", "賣權": "P"}.get(str(row.get("CallPut") or "").strip())
        if strike and price is not None and side:
            books.setdefault(month, {}).setdefault(strike, {})[side] = price
            day = day or datetime.strptime(str(row["Date"]), "%Y%m%d").date()
    return day, books


def _expiry(month: str) -> date:
    return third_wednesday(int(month[:4]), int(month[4:]))


def _weekdays_left(day: date, expiry: date) -> int:
    return sum((day + timedelta(days=n)).weekday() < 5 for n in range(1, (expiry - day).days + 1))


def _variance(book: dict[float, dict[str, float]], years: float) -> float | None:
    """One contract month's variance by the Cboe formula, from out-of-the-money prices around the forward."""
    both = [strike for strike, sides in book.items() if sides.get("C", 0) > LEAST_PRICE and sides.get("P", 0) > LEAST_PRICE]
    if not both:
        return None
    grow = math.exp(RATE * years)
    middle = min(both, key=lambda strike: abs(book[strike]["C"] - book[strike]["P"]))
    forward = middle + grow * (book[middle]["C"] - book[middle]["P"])
    below = [strike for strike in both if strike <= forward]
    if not below:
        return None
    base = max(below)
    prices = {base: (book[base]["C"] + book[base]["P"]) / 2}
    for strike, sides in book.items():
        price = sides.get("P" if strike < base else "C", 0)
        if strike != base and price > LEAST_PRICE:
            prices[strike] = price
    strikes = sorted(prices)
    if len(strikes) < 10:                                # too thin to say anything
        return None
    total = 0.0
    for index, strike in enumerate(strikes):
        low, high = strikes[max(index - 1, 0)], strikes[min(index + 1, len(strikes) - 1)]
        width = (high - low) / (2 if 0 < index < len(strikes) - 1 else 1)
        total += width / strike ** 2 * grow * prices[strike]
    return 2 / years * total - (forward / base - 1) ** 2 / years


def estimate(day: date, books: Book) -> float | None:
    """The 30-day index: the near and the next monthly contract, weighted to 30 days; the near one alone while it is itself
    30 days or more away (the exchange does not extrapolate: December 14-18, 2026 only match this way)."""
    months = sorted(month for month in books if _weekdays_left(day, _expiry(month)) > ROLL_TRADING_DAYS)[:2]
    if len(months) < 2:
        return None
    now = datetime.combine(day, CLOSE)
    near, following = ((datetime.combine(_expiry(month), SETTLES) - now).total_seconds() / (365 * 86400) for month in months)
    first, second = _variance(books[months[0]], near), _variance(books[months[1]], following)
    if first is None or second is None:
        return None
    if near >= THIRTY_DAYS:
        variance = first
    else:
        weight = (following - THIRTY_DAYS) / (following - near)
        variance = (near * first * weight + following * second * (1 - weight)) / THIRTY_DAYS
    return round(100 * math.sqrt(variance), 2) if variance > 0 else None


def due(newest: str | None, now: datetime) -> bool:
    """One trading day is worked out once: today's after 18:00 Taipei, otherwise the last weekday's."""
    day = now.date() if now.time() >= PUBLISHED else now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return not newest or newest < day.isoformat()

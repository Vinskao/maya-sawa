"""When Taiwan futures trade, and what a contract code means (docs/HOME_MARKET_CACHE.md)."""
import re
from datetime import datetime, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8))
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


def delivery_month(code: str, now: datetime) -> str | None:
    match = _CONTRACT.fullmatch(code)
    if not match:
        return None
    year = next(y for y in range(now.year, now.year + 10) if y % 10 == int(match[3]))
    return f"{year}{_MONTHS.index(match[2]) + 1:02d}"

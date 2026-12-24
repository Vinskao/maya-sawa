"""The rolling US watch list (docs/US_WATCH.md): strong large caps and large caps near earnings, followed automatically.

Owner, 2026-12-10: "美股要自動抓強勢，累積出一個滾動式的追蹤清單，或是財報附近的自動進入追蹤清單，有狀況就馬上 telegram".
Broadcom reported on 12/9 after the close and rallied the next day while nothing on the site followed it.

  enter   a stock with a market cap of MIN_MARKET_CAP or more is up STRONG_PCT or more today (Yahoo day_gainers), or
          a stock of EARNINGS_MIN_CAP or more reports between last night and EARNINGS_LEAD_DAYS ahead (Nasdaq calendar),
          or the analyst routine nominates it (POST /market/us-watch). Entering sends one Telegram message.
  stay    every new reason refreshes it; once inside, the intraday alert rules (±5%, pullback, bounce) watch it.
  leave   TTL_DAYS after its last reason, and not before EARNINGS_KEEP_DAYS after its report. ALWAYS never leaves.
  size    MAX_ROWS; when full, the stocks seen least recently leave first.

The rules are pure (`update`, `nominate`); `UsWatchMonitor` fetches, stores and sends.
"""
import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
STRONG_PCT = 5.0
MIN_MARKET_CAP = 10e9
EARNINGS_MIN_CAP = 20e9
EARNINGS_LEAD_DAYS = 2
EARNINGS_KEEP_DAYS = 5
TTL_DAYS = 10
MAX_ROWS = 25
ALWAYS = {"AVGO": "Broadcom"}  # 2026-12-10 owner: AI ASIC bellwether for 創意／聯發科／光通訊 holdings
TIMING = {"time-pre-market": "bmo", "time-after-hours": "amc"}
TIMING_ZH = {"bmo": "盤前", "amc": "盤後", "": "時間未定"}
SCREENER_URL = "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved"
CALENDAR_URL = "https://api.nasdaq.com/api/calendar/earnings"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
SCREEN_EVERY = timedelta(minutes=15)


# ---- parsers (pure) ----

def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _money(text) -> float | None:
    digits = re.sub(r"[^\d.]", "", str(text or ""))
    try:
        return float(digits) if digits else None
    except ValueError:
        return None


def parse_screener(payload: dict) -> list[dict]:
    """Yahoo predefined screener (day_gainers) -> [{symbol, name, pct, price, marketCap}]."""
    try:
        quotes = payload["finance"]["result"][0]["quotes"]
    except (KeyError, IndexError, TypeError):
        return []
    rows = []
    for quote in quotes or []:
        symbol, pct = str(quote.get("symbol") or "").upper(), _number(quote.get("regularMarketChangePercent"))
        if not symbol or pct is None:
            continue
        rows.append({"symbol": symbol, "name": quote.get("shortName") or quote.get("longName") or symbol, "pct": pct,
                     "price": _number(quote.get("regularMarketPrice")), "marketCap": _number(quote.get("marketCap"))})
    return rows


def parse_earnings_calendar(payload: dict, day: str) -> list[dict]:
    """Nasdaq earnings calendar for one day -> [{symbol, name, date, timing (bmo|amc|''), marketCap}]."""
    rows = ((payload or {}).get("data") or {}).get("rows") or []
    out = []
    for row in rows:
        symbol = str(row.get("symbol") or "").upper()
        if symbol:
            out.append({"symbol": symbol, "name": row.get("name") or symbol, "date": day,
                        "timing": TIMING.get(row.get("time"), ""), "marketCap": _money(row.get("marketCap"))})
    return out


def calendar_days(today: date) -> list[str]:
    """Last night's reports (already out) through EARNINGS_LEAD_DAYS ahead."""
    return [(today + timedelta(days=offset)).isoformat() for offset in range(-1, EARNINGS_LEAD_DAYS + 1)]


# ---- the list (pure) ----

def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _md(day: str) -> str:
    return f"{int(day[5:7])}/{int(day[8:10])}"


def _add(rows: dict, symbol: str, name: str, reason: dict, now: datetime, **fields) -> None:
    row = rows.get(symbol)
    if row is None:
        row = rows[symbol] = {"symbol": symbol, "name": name or symbol, "reasons": [], "addedAt": now.isoformat(),
                              "lastSeenAt": now.isoformat(), "earningsDate": None, "earningsTiming": None,
                              "pinned": symbol in ALWAYS}
    if name and row["name"] == symbol:
        row["name"] = name
    day = now.astimezone(NY).date().isoformat()
    if not any(r["kind"] == reason["kind"] and r["at"][:10] == day for r in row["reasons"]):
        row["reasons"].append({**reason, "at": now.astimezone(NY).isoformat()})
    row["lastSeenAt"] = now.isoformat()
    row.update({k: v for k, v in fields.items() if v is not None})


def _expired(row: dict, now: datetime) -> bool:
    if row.get("pinned"):
        return False
    if now - _time(row["lastSeenAt"]) <= timedelta(days=TTL_DAYS):
        return False
    if row.get("earningsDate"):
        after = datetime.combine(date.fromisoformat(row["earningsDate"]), datetime.min.time(), NY)
        if now < after + timedelta(days=EARNINGS_KEEP_DAYS):
            return False
    return True


def _finish(before: list[dict], rows: dict, now: datetime) -> tuple[list[dict], list[dict]]:
    for symbol, name in ALWAYS.items():
        if symbol not in rows:
            rows[symbol] = {"symbol": symbol, "name": name, "reasons": [{"kind": "pinned", "detail": "固定追蹤", "at": now.isoformat()}],
                            "addedAt": now.isoformat(), "lastSeenAt": now.isoformat(), "earningsDate": None,
                            "earningsTiming": None, "pinned": True}
    kept = [row for row in rows.values() if not _expired(row, now)]
    pinned = [row for row in kept if row.get("pinned")]
    others = sorted((row for row in kept if not row.get("pinned")), key=lambda r: r["lastSeenAt"], reverse=True)
    kept = pinned + others[:max(0, MAX_ROWS - len(pinned))]
    known = {row["symbol"] for row in before}
    entered = [row for row in kept if row["symbol"] not in known and not (row.get("pinned") and row["reasons"][-1]["kind"] == "pinned")]
    return sorted(kept, key=lambda r: r["symbol"]), entered


def _copy(rows: list[dict]) -> dict:
    return {row["symbol"]: {**row, "reasons": list(row["reasons"])} for row in rows}


def update(rows: list[dict], movers: list[dict], earnings: list[dict], now: datetime) -> tuple[list[dict], list[dict]]:
    """Apply today's strong movers and earnings calendar. Returns (new list, rows that just entered)."""
    out = _copy(rows)
    today = now.astimezone(NY).date()
    for item in movers:
        if (item.get("pct") or 0) >= STRONG_PCT and (item.get("marketCap") or 0) >= MIN_MARKET_CAP:
            _add(out, item["symbol"], item.get("name"), {"kind": "strong", "detail": f"單日強勢 {item['pct']:+.1f}%"}, now)
    for item in earnings:
        lead = (date.fromisoformat(item["date"]) - today).days
        if -1 <= lead <= EARNINGS_LEAD_DAYS and (item.get("marketCap") or 0) >= EARNINGS_MIN_CAP:
            timing = item.get("timing") or ""
            _add(out, item["symbol"], item.get("name"),
                 {"kind": "earnings", "detail": f"財報 {_md(item['date'])} {TIMING_ZH[timing]}"}, now,
                 earningsDate=item["date"], earningsTiming=timing)
    return _finish(rows, out, now)


def nominate(rows: list[dict], symbol: str, name: str, reason: str, now: datetime) -> tuple[list[dict], list[dict]]:
    """The analyst routine adds a stock it found (strong theme, read-through to holdings)."""
    out = _copy(rows)
    _add(out, symbol.strip().upper(), name, {"kind": "analyst", "detail": reason.strip()}, now)
    return _finish(rows, out, now)


def describe(row: dict) -> str:
    return "；".join(dict.fromkeys(r["detail"] for r in row["reasons"][-3:]))


def entry_message(row: dict) -> tuple[str, str]:
    title = f"美股追蹤清單新增：{row['symbol']} {row['name']}".strip()
    body = f"原因：{describe(row)}\n之後盤中漲跌 ±5%、自高點回落或自低點反彈 5 個百分點會即時通知；{TTL_DAYS} 天沒有新理由就移出。"
    return title, body


def alert_items(rows: list[dict]) -> list[dict]:
    """What the intraday monitor polls (intraday_alerts.check_us)."""
    return [{"code": row["symbol"], "name": row["name"], "market": "US", "context": f"追蹤原因：{describe(row)}"} for row in rows]


def visible(rows: list[dict]) -> list[dict]:
    return [{**row, "reason": describe(row),
             "expiresAt": None if row.get("pinned") else (_time(row["lastSeenAt"]) + timedelta(days=TTL_DAYS)).isoformat()}
            for row in rows]


# ---- fetching and sending ----

def fetch_movers(client: httpx.Client) -> list[dict]:
    response = client.get(SCREENER_URL, params={"scrIds": "day_gainers", "count": 100})
    response.raise_for_status()
    return parse_screener(response.json())


def fetch_earnings(client: httpx.Client, today: date) -> list[dict]:
    rows = []
    for day in calendar_days(today):
        try:
            response = client.get(CALENDAR_URL, params={"date": day}, headers={"Accept": "application/json"})
            response.raise_for_status()
            rows += parse_earnings_calendar(response.json(), day)
        except Exception as exc:
            logger.warning("Nasdaq earnings calendar for %s unavailable: %s", day, type(exc).__name__)
    return rows


def in_screen_hours(now: datetime) -> bool:
    """Weekdays 04:00-20:00 New York: pre-market through after-hours, when news moves US stocks."""
    local = now.astimezone(NY)
    return local.weekday() < 5 and 4 <= local.hour < 20


class UsWatchMonitor:
    """Called from the quote refresh loop. Screens every SCREEN_EVERY, reads the calendar once a New York day."""

    def __init__(self, db=None, send=None, movers=fetch_movers, earnings=fetch_earnings):
        self._db, self._send = db, send
        self._movers, self._earnings = movers, earnings
        self._last_screen: datetime | None = None
        self._calendar_day: date | None = None
        self._calendar: list[dict] = []

    def _store(self):
        if self._db is None:
            from ..databases.us_watch_db import us_watch_db
            self._db = us_watch_db
        return self._db

    def _notify(self, entered: list[dict]) -> None:
        send = self._send
        if send is None:
            from .telegram_notify import send
        for row in entered:
            try:
                send("move_quiet", *entry_message(row))
            except Exception:
                logger.warning("US watch entry message failed: %s", row["symbol"], exc_info=True)

    def _refresh(self, now: datetime) -> list[dict]:
        today = now.astimezone(NY).date()
        with httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}) as client:
            if self._calendar_day != today:
                self._calendar, self._calendar_day = self._earnings(client, today), today
            try:
                movers = self._movers(client)
            except Exception as exc:
                logger.warning("US strong-mover screen unavailable: %s", type(exc).__name__)
                movers = []
        db = self._store()
        rows, entered = update(db.load(), movers, self._calendar, now)
        db.save(rows)
        self._notify(entered)
        return entered

    async def refresh(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now(NY)
        if not in_screen_hours(now) or (self._last_screen and now - self._last_screen < SCREEN_EVERY):
            return []
        self._last_screen = now
        return await asyncio.to_thread(self._refresh, now)

    async def items(self) -> list[dict]:
        rows = await asyncio.to_thread(self._store().load)
        return alert_items(rows or [{"symbol": s, "name": n, "reasons": [{"detail": "固定追蹤"}]} for s, n in ALWAYS.items()])


us_watch_monitor = UsWatchMonitor()

"""Re-run an AI-analysis routine whose scheduled run missed the IBKR data, once the owner has logged in again.

IBKR has no headless login: the owner signs in to the Client Portal Gateway by hand, and the session lapses after
about a day. Japan, Korea and US holdings only get new bars while that session is alive. The routines run on fixed
schedules (cloud cron); when a schedule passes while its markets' bars are stale, the run is marked missed (the
routine itself pushes a login reminder). Once the owner logs in and the bars arrive, the routine is fired again,
at most once per session. Days with IB up fire nothing extra. Checks run after every IBKR collection pass (about
every 4 minutes) and when the owner opens the site.

Routines are fired through the Claude Code routine API (POST .../routines/{id}/fire) with a per-routine token
from the environment (MARKET_ROUTINE_TAIWAN_TOKEN, MARKET_ROUTINE_US_TOKEN). Without a token nothing is fired.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import Column, Date, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

logger = logging.getLogger(__name__)
TAIPEI = ZoneInfo("Asia/Taipei")
FIRE_URL = "https://api.anthropic.com/v1/claude_code/routines/{routine}/fire"
IB_STALE_AFTER = timedelta(minutes=15)  # the gateway is polled every 4 minutes while the session is alive
CATCH_UP_AFTER = timedelta(minutes=15)  # give the scheduled run time to finish before starting another


@dataclass(frozen=True)
class RoutineRun:
    key: str
    routine_id: str
    token_env: str
    markets: tuple[str, ...]  # overseas markets whose bars must be collected after the close
    weekdays: tuple[int, ...]  # Taipei weekdays (Mon=0) that follow a trading session
    ready: time  # Taipei time the session is closed; overseas bars must be collected after it
    fire_after: time  # Taipei time the day's local data is in, so the run may start
    scheduled: time  # Taipei time of the routine's own cron run


RUNS = (
    # Taiwan runs after every trading day; it does not wait on an IB login or overseas market bars.
    RoutineRun("taiwan", "trig_01ECP68tWfgM749sJa3gBiN9", "MARKET_ROUTINE_TAIWAN_TOKEN", (), (0, 1, 2, 3, 4),
               time(14, 30), time(21, 10), time(21, 15)),
    # New York closes 04:00 (EDT) / 05:00 (EST) Taipei, Tuesday to Saturday. Cron: 23:30 UTC.
    RoutineRun("us", "trig_01NETQT5DCSHj4TKwv45nbJR", "MARKET_ROUTINE_US_TOKEN", ("US",), (1, 2, 3, 4, 5),
               time(5, 30), time(5, 30), time(7, 30)),
)
MISSED = ":missed"  # AutomationFire.run suffix marking a session whose scheduled run had stale bars
ADDED = "added:"  # AutomationFire.run prefix: a newly added instrument's first analysis, once per code per day
ADDED_COLLECT_TIMEOUT = timedelta(minutes=15)  # a 92-day backfill of every Taiwan source takes a few minutes
EVENT_DAY = date(1970, 1, 1)  # stable primary-key date: event triggers are deduplicated for the event's lifetime


def session_date(run: RoutineRun, now: datetime) -> date | None:
    """The Taipei date of the session this run covers, or None when no closed session is waiting."""
    local = now.astimezone(TAIPEI)
    if local.weekday() in run.weekdays and local.time() >= run.fire_after:
        return local.date()
    return None


def ib_authenticated(last_portfolio_at: datetime | None, last_market_data_at: datetime | None, now: datetime) -> bool:
    """Both the portfolio reads and the market-data session (/iserver/auth/status) must be fresh.

    Portfolio reads can keep answering after the market-data session lapsed ("no bridge"), and only the latter
    collects overseas bars.
    """
    return all(at is not None and now - at <= IB_STALE_AFTER for at in (last_portfolio_at, last_market_data_at))


def bars_ready(run: RoutineRun, day: date, collected_at: dict[str, datetime | None]) -> bool:
    """Every market's holdings were collected after the session closed.

    collected_at maps a market to the oldest latest-successful bar collection among its holdings (None when a holding
    was never collected). A market without holdings is simply absent and does not block the run.
    """
    closed_at = datetime.combine(day, run.ready, TAIPEI)
    return all(collected_at[m] is not None and collected_at[m] >= closed_at for m in run.markets if m in collected_at)


def missed_runs(now: datetime, collected_at: dict[str, datetime | None]) -> list[RoutineRun]:
    """Runs whose scheduled time for today's session has passed while their bars were still stale."""
    missed = []
    for run in RUNS:
        day = session_date(run, now)
        if day is None or now < datetime.combine(day, run.scheduled, TAIPEI):
            continue
        if not bars_ready(run, day, collected_at):
            missed.append(run)
    return missed


def due_runs(now: datetime, fired: dict[str, date], collected_at: dict[str, datetime | None],
             missed: dict[str, date]) -> list[RoutineRun]:
    """Missed runs whose bars have since arrived, once the scheduled run has had time to finish, once per session."""
    due = []
    for run in RUNS:
        day = session_date(run, now)
        if day is None or fired.get(run.key) == day or missed.get(run.key) != day:
            continue
        if now < datetime.combine(day, run.scheduled, TAIPEI) + CATCH_UP_AFTER:
            continue
        if bars_ready(run, day, collected_at):
            due.append(run)
    return due


Base = declarative_base()


class AutomationFire(Base):
    __tablename__ = "maya_sawa_market_routine_fire"
    run = Column(Text, primary_key=True)
    session_date = Column(Date, primary_key=True)
    fired_at = Column(DateTime(timezone=True), nullable=False)
    session_url = Column(Text, nullable=False, default="")


class AutomationStore:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def last_fired(self) -> dict[str, date]:
        if not self.sessions:
            return {}
        with self.sessions() as session:
            rows = session.query(AutomationFire).all()
        latest: dict[str, date] = {}
        for row in rows:
            latest[row.run] = max(latest.get(row.run, row.session_date), row.session_date)
        return latest

    def record(self, run: str, day: date, session_url: str) -> bool:
        """Claim a run for a session date; False when another pod or check already did."""
        if not self.sessions:
            return False
        with self.sessions.begin() as session:
            if session.get(AutomationFire, (run, day)) is not None:
                return False
            session.add(AutomationFire(run=run, session_date=day, fired_at=datetime.now(timezone.utc), session_url=session_url))
        return True

    def release(self, run: str, day: date) -> None:
        """Drop a claim whose fire failed, so the next check retries."""
        if not self.sessions:
            return
        with self.sessions.begin() as session:
            row = session.get(AutomationFire, (run, day))
            if row is not None:
                session.delete(row)


_store: AutomationStore | None = None


def automation_store() -> AutomationStore:
    global _store
    if _store is None:
        from ..databases.market_dashboard_db import market_dashboard_db
        _store = AutomationStore(market_dashboard_db.engine)
    return _store


class IbkrSource:
    """What the checks need from the persisted IBKR data (never the live gateway)."""

    def __init__(self, db=None):
        self._db = db

    @property
    def db(self):
        if self._db is None:
            from ..databases.ibkr_research_db import get_ibkr_research_db
            self._db = get_ibkr_research_db()
        return self._db

    def last_portfolio_at(self) -> datetime | None:
        row = self.db.latest("ACCOUNT", "PRIVATE", "portfolio")
        return datetime.fromisoformat(row["fetchedAt"]) if row else None

    def last_market_data_at(self) -> datetime | None:
        """Last time the gateway reported an authenticated market-data session."""
        row = self.db.latest("ACCOUNT", "PRIVATE", "iserver_session")
        return datetime.fromisoformat(row["fetchedAt"]) if row else None

    def overseas_positions(self) -> list[tuple[str, str]]:
        from .ibkr_research import MARKETS
        row = self.db.latest("ACCOUNT", "PRIVATE", "portfolio")
        positions = (row or {}).get("payload", {}).get("positions", [])
        return [(p["code"], MARKETS.get(p.get("currency"), "UNKNOWN")) for p in positions
                if p.get("assetClass") == "STK" and MARKETS.get(p.get("currency")) not in (None, "UNKNOWN", "TW")]

    def bars_collected_at(self, code: str, market: str) -> datetime | None:
        row = self.db.latest(code, market, "history_raw")
        return datetime.fromisoformat(row["fetchedAt"]) if row else None


async def check(store: AutomationStore, source, now: datetime | None = None) -> dict:
    """Report the IBKR session and each routine's state for today, firing the ones that are due."""
    now = now or datetime.now(timezone.utc)
    last_seen = source.last_portfolio_at()
    authenticated = ib_authenticated(last_seen, source.last_market_data_at(), now)
    collected: dict[str, datetime | None] = {}
    for code, market in source.overseas_positions():  # a market is as fresh as its stalest holding
        at = source.bars_collected_at(code, market)
        if market not in collected:
            collected[market] = at
        elif collected[market] is not None:
            collected[market] = None if at is None else min(at, collected[market])
    claims = store.last_fired()
    fired = {key: day for key, day in claims.items() if not key.endswith(MISSED)}
    missed = {key[:-len(MISSED)]: day for key, day in claims.items() if key.endswith(MISSED)}
    for run in missed_runs(now, collected):
        day = session_date(run, now)
        if missed.get(run.key) != day and store.record(run.key + MISSED, day, ""):
            missed[run.key] = day
    due = {run.key for run in due_runs(now, fired, collected, missed)}
    runs = []
    for run in RUNS:
        day = session_date(run, now)
        entry = {"key": run.key, "sessionDate": day.isoformat() if day else None}
        if day is None:
            entry["state"] = "no-session"
        elif fired.get(run.key) == day:
            entry["state"] = "done"
        elif missed.get(run.key) != day:
            entry["state"] = "scheduled"  # the cron run covers it (or its time has not come yet)
        elif run.key not in due:
            entry["state"] = "waiting-ib"
        elif not os.environ.get(run.token_env, "").strip():
            entry["state"] = "not-configured"
        elif not store.record(run.key, day, ""):
            entry["state"] = "done"
        else:
            try:
                entry["sessionUrl"] = await fire_routine(run, (
                    f"補跑：今天的排程執行時 {', '.join(run.markets)} 的 IB 資料尚未更新（IB 未登入），"
                    f"現在已收集（{now.astimezone(TAIPEI):%Y-%m-%d %H:%M} 台北）。照原本規則執行；"
                    "已用今天資料更新過的標的會因沒有新資料而跳過，重點是先前因缺 IB 資料而跳過的標的。"))
                entry["state"] = "fired"
            except Exception as exc:  # token missing, routine API down: retry on the next check
                store.release(run.key, day)
                logger.warning("Routine %s not fired: %s", run.key, type(exc).__name__)
                entry["state"] = "error"
        runs.append(entry)
    # Signed in with the quote session down: it is reopened by itself (ibkr_market.reopen_due), nobody has to sign in again.
    signed_in = last_seen is not None and now - last_seen <= IB_STALE_AFTER
    return {"ib": {"authenticated": authenticated, "signedIn": signed_in, "lastSeenAt": last_seen.isoformat() if last_seen else None,
                   "loginUrl": os.environ.get("IBKR_LOGIN_URL", "")},
            "runs": runs}


async def fire_routine(run: RoutineRun, text: str) -> str:
    token = os.environ.get(run.token_env, "").strip()
    if not token:
        raise RuntimeError(f"{run.token_env} is not configured")
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(FIRE_URL.format(routine=run.routine_id), json={"text": text}, headers={
            "Authorization": f"Bearer {token}", "anthropic-beta": "experimental-cc-routine-2026-04-01",
            "anthropic-version": "2023-06-01", "Content-Type": "application/json"})
    response.raise_for_status()
    return str(response.json().get("claude_code_session_url", ""))


async def fire_analysis_event(store: AutomationStore, *, event_key: str, codes: list[str], reason: str,
                             now: datetime | None = None) -> dict:
    """Fire one targeted Taiwan analysis for a newly available report or company disclosure.

    Report claims already carry explicit instrument codes. This event path only accepts four-digit Taiwan
    tickers, records a stable idempotency key, and tells the routine to update those codes' AI analysis and
    research map. The report/event is data context; daily price-only changes are not a write trigger.
    """
    normalized = sorted({str(code).strip().upper() for code in codes
                         if str(code).strip().isdigit() and len(str(code).strip()) == 4})
    if not normalized:
        return {"state": "no-taiwan-codes", "codes": []}
    run = RUNS[0]
    if not os.environ.get(run.token_env, "").strip():
        return {"state": "not-configured", "codes": normalized}
    digest = hashlib.sha256(event_key.encode("utf-8")).hexdigest()[:32]
    fire_key = f"event:{digest}"
    if not store.record(fire_key, EVENT_DAY, ""):
        return {"state": "done", "codes": normalized}
    local_now = (now or datetime.now(timezone.utc)).astimezone(TAIPEI)
    listed = ", ".join(normalized)
    text = (
        f"事件更新：{reason}（{local_now:%Y-%m-%d %H:%M} 台北）。\n"
        f"只更新這些台股：{listed}。\n"
        "這是即時事件觸發，不受每週 Sonnet/Opus 輪替限制；請直接執行，不要跑輪替檢查後停止。"
        "先讀這些代碼的報告主張、公司事件、已保存研究圖和目前 AI 分析；有新證據才寫入。"
        "如新證據改變供應鏈位置、製程／產品階段、送樣、客戶驗證、爬坡或量產狀態，更新 productType=research，"
        "並在 technology assessment 和技術圖標示資料日期、來源與頁碼；同時依新證據更新 productType=stock AI 分析。"
        "若資料沒有改變判斷，不要重寫。不要更新其他市場或總經評論。"
    )
    try:
        url = await fire_routine(run, text)
    except Exception as exc:
        store.release(fire_key, EVENT_DAY)
        logger.warning("Taiwan analysis event %s not fired: %s", digest, type(exc).__name__)
        return {"state": "error", "codes": normalized}
    return {"state": "fired", "codes": normalized, "sessionUrl": url}


async def analyze_added(store: AutomationStore, items: list[dict], collect, now: datetime | None = None) -> dict:
    """Fill newly added instruments' data, then fire the Taiwan routine for just those codes.

    Custom picks come from the Taiwan contract search, so the Taiwan routine covers them. Without this the first
    analysis waited for the next 21:15 run. Each code is fired at most once per Taipei day; a failed fire is released
    so saving the list again retries. Collection errors do not block the fire: the routine reports missing data.
    """
    now = now or datetime.now(timezone.utc)
    run = RUNS[0]
    if not items:
        return {"state": "nothing-added", "codes": []}
    codes = [item["code"] for item in items]
    if not os.environ.get(run.token_env, "").strip():
        await _collect(collect, items)
        return {"state": "not-configured", "codes": codes}
    day = now.astimezone(TAIPEI).date()
    claimed = [item for item in items if store.record(f"{ADDED}{item['productType']}:{item['code']}", day, "")]
    if not claimed:
        return {"state": "done", "codes": codes}
    await _collect(collect, claimed)
    listed = "、".join(f"{item['code']} {item.get('name', '')}（{item['productType']}）" for item in claimed)
    try:
        url = await fire_routine(run, (
            f"新增標的：使用者剛把 {listed} 加入看盤清單（{now.astimezone(TAIPEI):%Y-%m-%d %H:%M} 台北），"
            "這些標的的歷史價量、籌碼與財報資料剛補抓。這次只為這些標的建立研究圖（productType=research，"
            "沒有研究圖就依 research-guide.md 建立第一版）並寫第一份 AI 分析，照原本規則與格式；"
            "不要重跑其他標的，也不要寫總經。若某項資料仍缺，照實寫明缺什麼。"))
    except Exception as exc:  # token revoked, routine API down: the next save retries
        for item in claimed:
            store.release(f"{ADDED}{item['productType']}:{item['code']}", day)
        logger.warning("Routine for added instruments not fired: %s", type(exc).__name__)
        return {"state": "error", "codes": codes}
    return {"state": "fired", "codes": [item["code"] for item in claimed], "sessionUrl": url}


async def _collect(collect, items: list[dict]) -> None:
    try:
        await asyncio.wait_for(collect(items), ADDED_COLLECT_TIMEOUT.total_seconds())
    except Exception as exc:
        logger.warning("Data for added instruments is incomplete: %s", type(exc).__name__)

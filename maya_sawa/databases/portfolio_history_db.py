"""Time-series history of the merged (Taiwan + overseas) portfolio.

Snapshots are written periodically so the dashboard has a historical record
beyond the volatile Redis cache. The full merged payload is stored as JSON for
replay, alongside scalar region columns for easy charting/aggregation.

DB target follows the rest of maya-sawa: the main DB connection (DB_* env),
which is Neon locally and the in-cluster Postgres in OKE.
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Numeric,
    Text,
    UniqueConstraint,
    create_engine,
    pool,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy.dialects.postgresql import insert
from decimal import Decimal, InvalidOperation

from ..core.config.config import Config

logger = logging.getLogger(__name__)
Base = declarative_base()


class PortfolioHistory(Base):
    __tablename__ = "maya_sawa_portfolio_history"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    captured_at = Column(DateTime(timezone=True), nullable=False, index=True)
    usd_twd_rate = Column(Numeric, nullable=True)

    total_cash = Column(Numeric, nullable=True)
    total_assets = Column(Numeric, nullable=True)
    total_pnl = Column(Numeric, nullable=True)
    total_leverage = Column(Numeric, nullable=True)

    tw_cash = Column(Numeric, nullable=True)
    tw_assets = Column(Numeric, nullable=True)
    tw_pnl = Column(Numeric, nullable=True)

    os_cash = Column(Numeric, nullable=True)
    os_assets = Column(Numeric, nullable=True)
    os_pnl = Column(Numeric, nullable=True)

    snapshot = Column(Text, nullable=False)  # full merged portfolio (JSON)
    created_at = Column(DateTime(timezone=True), nullable=False)


class TaiwanPortfolioHistory(Base):
    """Every successful Shioaji valuation, in TWD."""
    __tablename__ = "maya_sawa_taiwan_portfolio_history"
    __table_args__ = (UniqueConstraint("source", "valued_at", name="uq_tw_portfolio_source_time"),)

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    valued_at = Column(DateTime(timezone=True), nullable=False, index=True)
    total_assets = Column(Numeric, nullable=False)
    cash_balance = Column(Numeric, nullable=True)
    stock_market_value = Column(Numeric, nullable=True)
    futures_equity = Column(Numeric, nullable=True)
    total_pnl = Column(Numeric, nullable=True)
    source = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)


class TaiwanPortfolioDailyHistory(Base):
    """Latest successful Taiwan valuation for each Taiwan-local calendar day."""
    __tablename__ = "maya_sawa_taiwan_portfolio_daily_history"
    __table_args__ = (UniqueConstraint("source", "valuation_date", name="uq_tw_portfolio_daily_source_date"),)

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    valuation_date = Column(Text, nullable=False, index=True)
    valued_at = Column(DateTime(timezone=True), nullable=False)
    total_assets = Column(Numeric, nullable=False)
    cash_balance = Column(Numeric, nullable=True)
    stock_market_value = Column(Numeric, nullable=True)
    futures_equity = Column(Numeric, nullable=True)
    total_pnl = Column(Numeric, nullable=True)
    source = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)


class BrokerAccountSnapshot(Base):
    """Owner-entered (later API-fed) balance snapshots of outside brokers, e.g. Schwab."""
    __tablename__ = "maya_sawa_broker_account_snapshot"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    broker = Column(Text, nullable=False, index=True)
    account_mask = Column(Text, nullable=False)
    valued_at = Column(DateTime(timezone=True), nullable=False, index=True)
    total_value = Column(Numeric, nullable=False)
    cash = Column(Numeric, nullable=True)
    currency = Column(Text, nullable=False)
    source = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)


# "cash" is money outside every broker (bank account, cash at home), entered by hand like Schwab.
BROKERS = {"schwab": "USD", "cash": "TWD"}


BROKER_VALUED_AT_MAX_AGE_DAYS = 366
BROKER_VALUED_AT_SKEW = timedelta(minutes=5)


def _valued_at(raw: Any, now: datetime) -> datetime:
    """When the numbers were true (e.g. the time on the app screenshot), not when someone pressed Sync.

    Blank means now. No timezone means Taipei time, because the Palais card sends a datetime-local value.
    """
    if raw is None or not str(raw).strip():
        return now
    try:
        value = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("valuedAt must be a date and time like 2026-12-10T23:59") from None
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("Asia/Taipei"))
    value = value.astimezone(timezone.utc)
    if value > now + BROKER_VALUED_AT_SKEW:
        raise ValueError("valuedAt cannot be in the future")
    if value < now - timedelta(days=BROKER_VALUED_AT_MAX_AGE_DAYS):
        raise ValueError("valuedAt is more than a year old")
    return value


def broker_snapshot_values(broker: str, body: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Validate a snapshot body; raise ValueError with a short reason."""
    if broker not in BROKERS:
        raise ValueError("unknown broker")
    try:
        total = Decimal(str(body["totalValue"]))
        cash = None if body.get("cash") in (None, "") else Decimal(str(body["cash"]))
    except (KeyError, InvalidOperation):
        raise ValueError("totalValue and cash must be numbers") from None
    if not total.is_finite() or total < 0 or (cash is not None and (not cash.is_finite() or cash < 0)):
        raise ValueError("values must be non-negative numbers")
    if cash is not None and cash > total:
        raise ValueError("cash cannot exceed total value")
    mask = str(body.get("accountMask") or "").strip()[-4:]
    if mask and not mask.isdigit():
        raise ValueError("accountMask must be the last 4 digits")
    return dict(broker=broker, account_mask=mask, valued_at=_valued_at(body.get("valuedAt"), now), total_value=total, cash=cash,
                currency=BROKERS[broker], source=str(body.get("source") or "manual")[:32], created_at=now)


def broker_snapshot_json(row: "BrokerAccountSnapshot") -> dict[str, Any]:
    total = float(row.total_value)
    cash = float(row.cash) if row.cash is not None else None
    return {
        "broker": row.broker, "accountMask": row.account_mask, "valuedAt": row.valued_at.isoformat(),
        "totalValue": total, "cash": cash, "holdings": None if cash is None else round(total - cash, 2),
        "currency": row.currency, "source": row.source,
    }


def taiwan_history_values(portfolio: dict[str, Any]) -> Optional[dict[str, Any]]:
    # Only accept complete, unmerged source valuations. Never turn failed API
    # responses or replayed cache reads into apparent market movements.
    if portfolio.get("ibkr") or portfolio.get("accountErrors") or not portfolio.get("balanceAvailable"):
        return None
    try:
        valued_at = datetime.fromisoformat(portfolio["fetchedAt"].replace("Z", "+00:00"))
        if valued_at.tzinfo is None:
            return None
        total = Decimal(str(portfolio["totalAssetsEstimated"]))
        if not total.is_finite():
            return None
        values = {}
        for column, key in (("cash_balance", "cashBalance"), ("stock_market_value", "stockMarketValue"),
                            ("futures_equity", "futuresEquity"), ("total_pnl", "totalPnl")):
            value = portfolio.get(key)
            values[column] = Decimal(str(value)) if value is not None else None
            if values[column] is not None and not values[column].is_finite():
                return None
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    # Store one point per Taiwan-local day in a separate rollup table, retaining
    # every original intraday valuation in TaiwanPortfolioHistory.
    from zoneinfo import ZoneInfo
    valuation_date = valued_at.astimezone(ZoneInfo("Asia/Taipei")).date().isoformat()
    return dict(values, valued_at=valued_at, valuation_date=valuation_date, total_assets=total,
                source=portfolio.get("source") or "Sinopac Shioaji",
                created_at=datetime.now(timezone.utc))


class PortfolioHistoryDatabase:
    _instance = None
    _engine = None
    _session_factory = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    _last_write_monotonic: float = 0.0

    def __init__(self) -> None:
        if self._engine is None:
            self._initialize_engine()
        self._interval_seconds = int(
            os.getenv("PORTFOLIO_HISTORY_INTERVAL_SECONDS", "3600")
        )

    def _initialize_engine(self) -> None:
        db_url = Config.DB_CONNECTION_STRING  # main Postgres: Neon local / in-cluster
        if not db_url:
            logger.warning("Portfolio history database URL not configured")
            return
        self._engine = create_engine(
            db_url,
            poolclass=pool.QueuePool,
            pool_size=2,
            max_overflow=5,
            pool_timeout=30,
            pool_recycle=1800,
            echo=False,
        )
        self._session_factory = sessionmaker(bind=self._engine)
        try:
            Base.metadata.create_all(self._engine)
            self._backfill_taiwan_daily_history()
        except Exception:
            logger.exception("Failed to ensure portfolio_history table")
        logger.info("Portfolio history database initialized")

    def _backfill_taiwan_daily_history(self) -> None:
        """Seed the daily rollup from existing intraday rows without deleting them."""
        with self._engine.begin() as connection:
            connection.exec_driver_sql("""
                INSERT INTO public.maya_sawa_taiwan_portfolio_daily_history
                    (valuation_date, valued_at, total_assets, cash_balance, stock_market_value,
                     futures_equity, total_pnl, source, created_at)
                SELECT DISTINCT ON (source, (valued_at AT TIME ZONE 'Asia/Taipei')::date)
                    (valued_at AT TIME ZONE 'Asia/Taipei')::date::text,
                    valued_at, total_assets, cash_balance, stock_market_value,
                    futures_equity, total_pnl, source, created_at
                FROM public.maya_sawa_taiwan_portfolio_history
                ORDER BY source, (valued_at AT TIME ZONE 'Asia/Taipei')::date, valued_at DESC, id DESC
                ON CONFLICT (source, valuation_date) DO UPDATE SET
                    valued_at = EXCLUDED.valued_at,
                    total_assets = EXCLUDED.total_assets,
                    cash_balance = EXCLUDED.cash_balance,
                    stock_market_value = EXCLUDED.stock_market_value,
                    futures_equity = EXCLUDED.futures_equity,
                    total_pnl = EXCLUDED.total_pnl,
                    created_at = EXCLUDED.created_at
                WHERE EXCLUDED.valued_at > maya_sawa_taiwan_portfolio_daily_history.valued_at
            """)

    def is_available(self) -> bool:
        return self._engine is not None

    @contextmanager
    def get_session(self):
        if self._session_factory is None:
            raise RuntimeError("Portfolio history database not initialized")
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def record_taiwan(self, portfolio: dict[str, Any]) -> bool:
        values = taiwan_history_values(portfolio)
        if values is None or not self.is_available():
            return False
        with self.get_session() as session:
            history_values = {key: value for key, value in values.items() if key != "valuation_date"}
            session.execute(insert(TaiwanPortfolioHistory).values(**history_values)
                .on_conflict_do_nothing(constraint="uq_tw_portfolio_source_time"))
            result = session.execute(insert(TaiwanPortfolioDailyHistory).values(**values)
                .on_conflict_do_update(
                    constraint="uq_tw_portfolio_daily_source_date",
                    set_={key: value for key, value in values.items() if key not in {"source", "valuation_date"}},
                    where=TaiwanPortfolioDailyHistory.valued_at < values["valued_at"],
                ))
            return result.rowcount == 1

    def record(self, portfolio: dict[str, Any]) -> bool:
        """Insert one snapshot row. Returns False if the DB is unavailable."""
        if not self.is_available():
            return False
        regions = portfolio.get("regions") or {}
        tw = regions.get("taiwan") or {}
        os_ = regions.get("overseas") or {}
        total = regions.get("total") or {}
        ibkr = portfolio.get("ibkr") or {}
        now = datetime.now(timezone.utc)
        row = PortfolioHistory(
            captured_at=now,
            usd_twd_rate=ibkr.get("usdTwdRate"),
            total_cash=total.get("cash"),
            total_assets=total.get("totalAssets"),
            total_pnl=total.get("totalPnl"),
            total_leverage=total.get("leverage"),
            tw_cash=tw.get("cash"),
            tw_assets=tw.get("totalAssets"),
            tw_pnl=tw.get("totalPnl"),
            os_cash=os_.get("cash"),
            os_assets=os_.get("totalAssets"),
            os_pnl=os_.get("totalPnl"),
            snapshot=json.dumps(portfolio, ensure_ascii=True, default=str),
            created_at=now,
        )
        with self.get_session() as session:
            session.add(row)
        return True

    def record_if_due(self, portfolio: dict[str, Any]) -> bool:
        """Record a snapshot at most once per PORTFOLIO_HISTORY_INTERVAL_SECONDS."""
        if not self.is_available():
            return False
        now = time.monotonic()
        if self._last_write_monotonic and (
            now - self._last_write_monotonic < self._interval_seconds
        ):
            return False
        try:
            recorded = self.record(portfolio)
        except Exception:
            logger.exception("Failed to record portfolio history")
            return False
        if recorded:
            self._last_write_monotonic = now
        return recorded

    def latest_snapshot(self) -> Optional[dict[str, Any]]:
        """Return the most recent merged portfolio payload, or None."""
        if not self.is_available():
            return None
        with self.get_session() as session:
            row = (
                session.query(PortfolioHistory)
                .order_by(PortfolioHistory.captured_at.desc())
                .first()
            )
            if row is None:
                return None
            return json.loads(row.snapshot)

    def record_broker_snapshot(self, values: dict[str, Any]) -> dict[str, Any]:
        with self.get_session() as session:
            row = BrokerAccountSnapshot(**values)
            session.add(row)
            session.flush()
            return broker_snapshot_json(row)

    def broker_snapshots(self, broker: str, limit: int = 60) -> list[dict[str, Any]]:
        """Newest first."""
        with self.get_session() as session:
            rows = (session.query(BrokerAccountSnapshot).filter(BrokerAccountSnapshot.broker == broker)
                    .order_by(BrokerAccountSnapshot.valued_at.desc()).limit(min(max(limit, 1), 1000)).all())
            return [broker_snapshot_json(r) for r in rows]

    def daily_account_values(self) -> list[dict[str, Any]]:
        """USD/TWD, IBKR and Binance (USD) from the last merged snapshot of every Taipei day, oldest first."""
        with self._engine.connect() as connection:
            rows = connection.exec_driver_sql("""
                WITH last AS (
                    SELECT DISTINCT ON ((captured_at AT TIME ZONE 'Asia/Taipei')::date)
                        (captured_at AT TIME ZONE 'Asia/Taipei')::date::text AS d, usd_twd_rate, snapshot::json AS s
                    FROM public.maya_sawa_portfolio_history
                    ORDER BY (captured_at AT TIME ZONE 'Asia/Taipei')::date, captured_at DESC)
                SELECT d, usd_twd_rate, s->'ibkr'->'usd'->>'netLiquidation', s->'binance'->'usdt'->>'total' FROM last ORDER BY d
            """).fetchall()
        return [{"date": d, **{k: None if v is None else float(v) for k, v in (("usdTwd", fx), ("ibkr", ibkr), ("binance", binance))}}
                for d, fx, ibkr, binance in rows]

    def history(self, limit: int = 90) -> list[dict[str, Any]]:
        """Return one Taiwan portfolio total per calendar day, oldest first."""
        limit = min(max(limit, 1), 1830)
        with self.get_session() as session:
            rows = (
                session.query(TaiwanPortfolioDailyHistory)
                .order_by(TaiwanPortfolioDailyHistory.valuation_date.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "date": r.valuation_date,
                    "valuedAt": r.valued_at.isoformat() if r.valued_at else None,
                    "totalAssets": float(r.total_assets),
                    "cashBalance": float(r.cash_balance) if r.cash_balance is not None else None,
                    "stockMarketValue": float(r.stock_market_value) if r.stock_market_value is not None else None,
                    "futuresEquity": float(r.futures_equity) if r.futures_equity is not None else None,
                    "totalPnl": float(r.total_pnl) if r.total_pnl is not None else None,
                }
                for r in reversed(rows)
            ]


portfolio_history_db = PortfolioHistoryDatabase()

"""What members entered about their own assets (docs/MEMBER_ASSETS.md). Every query carries the account number of the sign-in."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import Column, DateTime, Float, Text, UniqueConstraint, delete, func, select
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()
FIELDS = ("account", "market", "code", "name", "quantity", "cost", "currency", "price")
PROPOSAL_DAYS, MAX_PROPOSALS = 30, 5


class Changed(Exception):
    """The holdings are no longer the ones the member looked at before pressing confirm."""


class TooMany(Exception):
    pass


class MemberHolding(Base):
    __tablename__ = "maya_sawa_member_holding"
    __table_args__ = (UniqueConstraint("subject", "account", "market", "code"),)
    id = Column(Text, primary_key=True)
    subject = Column(Text, nullable=False, index=True)
    account = Column(Text, nullable=False)      # a name the member chose; never a broker account number
    market = Column(Text, nullable=False)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    quantity = Column(Float, nullable=False)
    cost = Column(Float)                        # average cost of one unit
    currency = Column(Text, nullable=False)
    price = Column(Float)                       # typed by the member, only for things without a market price
    updated_at = Column(DateTime(timezone=True), nullable=False)


class MemberAssetProposal(Base):
    __tablename__ = "maya_sawa_member_asset_proposal"
    id = Column(Text, primary_key=True)
    subject = Column(Text, nullable=False, index=True)
    mode = Column(Text, nullable=False)
    rows = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)


class MemberAssetDay(Base):
    __tablename__ = "maya_sawa_member_asset_day"
    subject = Column(Text, primary_key=True)
    day = Column(Text, primary_key=True)        # Taipei date
    value_twd = Column(Float, nullable=False)


def _holding(row) -> dict:
    return {"id": row.id, **{field: getattr(row, field) for field in FIELDS}}


class MemberAssetsDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def _open(self):
        if not self.sessions:
            raise RuntimeError("Member asset storage unavailable")
        return self.sessions

    def holdings(self, subject: str) -> list[dict]:
        with self._open()() as session:
            return self._read(session, subject)

    @staticmethod
    def _read(session, subject: str) -> list[dict]:
        rows = session.scalars(select(MemberHolding).where(MemberHolding.subject == subject)
                               .order_by(MemberHolding.account, MemberHolding.market, MemberHolding.code))
        return [_holding(row) for row in rows]

    def apply(self, subject: str, plan, proposal: str | None = None) -> None:
        """`plan(current)` returns (rows to write, ids to delete) or raises; read, decision and write are one transaction."""
        now = datetime.now(timezone.utc)
        with self._open().begin() as session:
            write, remove = plan(self._read(session, subject))
            if remove:
                session.execute(delete(MemberHolding).where(MemberHolding.subject == subject, MemberHolding.id.in_(remove)))
            for row in write:
                session.merge(MemberHolding(id=row.get("id") or str(uuid4()), subject=subject, updated_at=now,
                                            **{field: row.get(field) for field in FIELDS}))
            if proposal:
                session.execute(delete(MemberAssetProposal).where(MemberAssetProposal.subject == subject, MemberAssetProposal.id == proposal))

    def remove(self, subject: str, holding: str) -> bool:
        with self._open().begin() as session:
            return session.execute(delete(MemberHolding).where(MemberHolding.subject == subject, MemberHolding.id == holding)).rowcount == 1

    def erase(self, subject: str) -> None:
        with self._open().begin() as session:
            for table in (MemberHolding, MemberAssetProposal, MemberAssetDay):
                session.execute(delete(table).where(table.subject == subject))

    def propose(self, subject: str, mode: str, rows: list[dict]) -> str:
        now = datetime.now(timezone.utc)
        with self._open().begin() as session:
            session.execute(delete(MemberAssetProposal).where(MemberAssetProposal.created_at < now - timedelta(days=PROPOSAL_DAYS)))
            if session.scalar(select(func.count()).select_from(MemberAssetProposal).where(MemberAssetProposal.subject == subject)) >= MAX_PROPOSALS:
                raise TooMany()
            key = str(uuid4())
            session.add(MemberAssetProposal(id=key, subject=subject, mode=mode, rows=json.dumps(rows, ensure_ascii=False), created_at=now))
            return key

    def proposals(self, subject: str) -> list[dict]:
        since = datetime.now(timezone.utc) - timedelta(days=PROPOSAL_DAYS)
        with self._open()() as session:
            rows = session.scalars(select(MemberAssetProposal).where(MemberAssetProposal.subject == subject,
                                   MemberAssetProposal.created_at >= since).order_by(MemberAssetProposal.created_at))
            return [{"id": row.id, "mode": row.mode, "rows": json.loads(row.rows), "createdAt": row.created_at.isoformat()} for row in rows]

    def discard(self, subject: str, proposal: str) -> bool:
        with self._open().begin() as session:
            return session.execute(delete(MemberAssetProposal).where(
                MemberAssetProposal.subject == subject, MemberAssetProposal.id == proposal)).rowcount == 1

    def instruments(self, limit: int = 1000) -> set[tuple[str, str]]:
        """Distinct market codes, without whose they are."""
        with self._open()() as session:
            rows = session.execute(select(MemberHolding.market, MemberHolding.code).where(
                MemberHolding.market.in_(("TW", "US", "JP", "KR", "HK"))).distinct().limit(limit))
            return {(market, code) for market, code in rows}

    def subjects(self) -> list[str]:
        with self._open()() as session:
            return list(session.scalars(select(MemberHolding.subject).distinct()))

    def save_day(self, subject: str, day: str, value: float) -> None:
        with self._open().begin() as session:
            # Everything may have been erased since the value was calculated: then nothing is written.
            if session.scalar(select(MemberHolding.id).where(MemberHolding.subject == subject).limit(1)):
                session.merge(MemberAssetDay(subject=subject, day=day, value_twd=value))

    def days(self, subject: str) -> list[dict]:
        with self._open()() as session:
            return [{"date": row.day, "valueTwd": row.value_twd} for row in session.scalars(
                select(MemberAssetDay).where(MemberAssetDay.subject == subject).order_by(MemberAssetDay.day))]

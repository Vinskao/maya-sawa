"""One row per instrument: a year of daily bars and the last quote from a free source (services/price_fallback.py)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class PriceBars(Base):
    __tablename__ = "maya_sawa_price_bars"
    market = Column(Text, primary_key=True)
    code = Column(Text, primary_key=True)
    source = Column(Text, nullable=False)
    payload = Column(Text, nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False)


class PriceBarsDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def save(self, market: str, code: str, source: str, payload: dict) -> None:
        if not self.sessions:
            raise RuntimeError("Price storage unavailable")
        with self.sessions.begin() as session:
            session.merge(PriceBars(market=market, code=code, source=source, payload=json.dumps(payload, ensure_ascii=False),
                                    fetched_at=datetime.now(timezone.utc)))

    def read(self, items: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
        """{(market, code): {source, fetchedAt, bars, quote}} for the stored ones."""
        if not self.sessions or not items:
            return {}
        wanted = set(items)
        with self.sessions() as session:
            rows = session.query(PriceBars).filter(PriceBars.code.in_([code for _, code in wanted])).all()
        return {(row.market, row.code): {"source": row.source, "fetchedAt": _utc(row.fetched_at).isoformat(), **json.loads(row.payload)}
                for row in rows if (row.market, row.code) in wanted}

    def fetched(self) -> dict[tuple[str, str], datetime]:
        if not self.sessions:
            return {}
        with self.sessions() as session:
            return {(m, c): _utc(at) for m, c, at in session.query(PriceBars.market, PriceBars.code, PriceBars.fetched_at).all()}


def _utc(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)

"""Market-wide three-institutional-investor net buying/selling per trading day (TWSE BFI82U), in TWD."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import BigInteger, Column, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class InstitutionalTotal(Base):
    __tablename__ = "maya_sawa_market_institutional_total"
    day = Column(Text, primary_key=True)  # YYYY-MM-DD
    foreign_net = Column(BigInteger, nullable=False)  # 外資及陸資 + 外資自營商
    trust_net = Column(BigInteger, nullable=False)
    dealer_net = Column(BigInteger, nullable=False)   # 自行買賣 + 避險
    total_net = Column(BigInteger, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class InstitutionalTotalDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def _require(self):
        if not self.sessions:
            raise RuntimeError("Institutional total database unavailable")

    def upsert(self, row: dict) -> None:
        self._require()
        with self.sessions.begin() as session:
            session.merge(InstitutionalTotal(day=row["date"], foreign_net=int(row["foreign"]), trust_net=int(row["trust"]),
                                             dealer_net=int(row["dealer"]), total_net=int(row["total"]),
                                             updated_at=datetime.now(timezone.utc)))

    def days(self, since: date, until: date) -> set[str]:
        self._require()
        with self.sessions() as session:
            rows = session.query(InstitutionalTotal.day).filter(InstitutionalTotal.day >= since.isoformat(),
                                                                InstitutionalTotal.day <= until.isoformat()).all()
            return {row.day for row in rows}

    def recent(self, today: date, days: int = 40) -> list[dict]:
        """Rows from the last `days` calendar days up to today, oldest first."""
        self._require()
        with self.sessions() as session:
            rows = (session.query(InstitutionalTotal)
                    .filter(InstitutionalTotal.day >= (today - timedelta(days=days)).isoformat(), InstitutionalTotal.day <= today.isoformat())
                    .order_by(InstitutionalTotal.day).all())
            return [{"date": r.day, "foreign": r.foreign_net, "trust": r.trust_net, "dealer": r.dealer_net, "total": r.total_net}
                    for r in rows]


def _default_db():
    from .market_dashboard_db import market_dashboard_db
    return InstitutionalTotalDatabase(market_dashboard_db.engine)


institutional_total_db = _default_db()

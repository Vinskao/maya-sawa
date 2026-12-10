"""Storage for the rolling US watch list (see services/us_watch.py for the rules)."""
import json
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class UsWatch(Base):
    __tablename__ = "maya_sawa_us_watch"
    symbol = Column(Text, primary_key=True)
    payload = Column(Text, nullable=False)  # the whole row (reasons, earnings date, pinned) as us_watch builds it
    updated_at = Column(DateTime(timezone=True), nullable=False)


class UsWatchDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def load(self) -> list[dict]:
        if not self.sessions:
            raise RuntimeError("US watch list database unavailable")
        with self.sessions() as session:
            return [json.loads(row.payload) for row in session.query(UsWatch).order_by(UsWatch.symbol).all()]

    def save(self, rows: list[dict]) -> None:
        now = datetime.now(timezone.utc)
        with self.sessions.begin() as session:
            session.query(UsWatch).delete()
            for row in rows:
                session.add(UsWatch(symbol=row["symbol"], payload=json.dumps(row, ensure_ascii=False), updated_at=now))


def _default_db():
    from .market_dashboard_db import market_dashboard_db
    return UsWatchDatabase(market_dashboard_db.engine)


us_watch_db = _default_db()

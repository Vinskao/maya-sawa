"""When each schedule last worked and last failed: one row a schedule, no history (docs/SCHEDULE_BOARD.md)."""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class ScheduleRun(Base):
    __tablename__ = "maya_sawa_schedule_run"
    schedule = Column(Text, primary_key=True)
    ok_at = Column(DateTime(timezone=True))
    failed_at = Column(DateTime(timezone=True))


def aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=value.tzinfo or timezone.utc) if value else None


class ScheduleRunDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def record(self, schedule: str, ok: bool, at: datetime) -> None:
        """Only ever moves forward, so an old proof read again changes nothing."""
        if not self.sessions:
            return
        at = at.astimezone(timezone.utc)
        with self.sessions.begin() as session:
            row = session.get(ScheduleRun, schedule)
            if row is None:
                row = ScheduleRun(schedule=schedule)
                session.add(row)
            field = "ok_at" if ok else "failed_at"
            before = aware(getattr(row, field))
            if before is None or at > before:
                setattr(row, field, at)

    def all(self) -> dict[str, tuple[datetime | None, datetime | None]]:
        if not self.sessions:
            return {}
        with self.sessions() as session:
            return {row.schedule: (aware(row.ok_at), aware(row.failed_at)) for row in session.query(ScheduleRun)}


_db: ScheduleRunDatabase | None = None


def schedule_run_db() -> ScheduleRunDatabase:
    global _db
    if _db is None:
        from .market_dashboard_db import market_dashboard_db
        _db = ScheduleRunDatabase(market_dashboard_db.engine)
    return _db

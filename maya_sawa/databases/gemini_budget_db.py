"""What Gemini may still cost today: one row per Taipei day, in micro US dollars (docs/GEMINI_BUDGET.md)."""
from datetime import date

from sqlalchemy import BigInteger, Column, Date, Integer, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class GeminiSpendRow(Base):
    __tablename__ = "maya_sawa_gemini_spend"

    day = Column(Date, primary_key=True)
    micros = Column(BigInteger, nullable=False, default=0)
    calls = Column(Integer, nullable=False, default=0)


class GeminiBudgetDatabase:
    def __init__(self, engine):
        if engine is None:
            raise RuntimeError("Gemini budget database unavailable")
        self.sessions = sessionmaker(bind=engine)
        Base.metadata.create_all(engine)

    def spent(self, day: date) -> int:
        with self.sessions() as session:
            row = session.get(GeminiSpendRow, day)
            return row.micros if row else 0

    def take(self, day: date, micros: int, cap: int) -> bool:
        """Add the cost unless it would pass the cap. One conditional UPDATE, so parallel calls cannot overshoot together."""
        try:
            with self.sessions.begin() as session:
                if session.get(GeminiSpendRow, day) is None:
                    session.add(GeminiSpendRow(day=day, micros=0, calls=0))
        except IntegrityError:
            pass  # another request opened the day first
        with self.sessions.begin() as session:
            changed = session.execute(
                update(GeminiSpendRow)
                .where(GeminiSpendRow.day == day, GeminiSpendRow.micros + micros <= cap)
                .values(micros=GeminiSpendRow.micros + micros, calls=GeminiSpendRow.calls + 1)
                .execution_options(synchronize_session=False))
            return changed.rowcount == 1

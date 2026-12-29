"""The figures of the tracked companies, one row per day (rules: services/company_ranking.py)."""
import json
from datetime import date, datetime, timezone

from sqlalchemy import Column, Date, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class CompanyFigures(Base):
    __tablename__ = "maya_sawa_company_figures"
    day = Column(Date, primary_key=True)
    payload = Column(Text, nullable=False)   # [{recordCode, name, nameEn, market, lists, day, figures}]
    recorded_at = Column(DateTime(timezone=True), nullable=False)


class CompanyRankingDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def latest(self) -> dict | None:
        with self.sessions() as session:
            row = session.query(CompanyFigures).order_by(CompanyFigures.day.desc()).first()
            return {"day": row.day.isoformat(), "companies": json.loads(row.payload)} if row else None

    def save(self, day: date, companies: list[dict]) -> None:
        with self.sessions.begin() as session:
            session.merge(CompanyFigures(day=day, payload=json.dumps(companies, ensure_ascii=False), recorded_at=datetime.now(timezone.utc)))


def default_db() -> CompanyRankingDatabase:
    from .market_dashboard_db import market_dashboard_db
    return CompanyRankingDatabase(market_dashboard_db.engine)

"""Every investor conference (法說會) of a followed Taiwan stock, with the deck's key points, so analyses and posts can say
what the company said last time. Rows come from MOPS (services/investor_conferences.py)."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Column, Date, DateTime, Integer, Text, UniqueConstraint
from sqlalchemy.orm import declarative_base, sessionmaker

from ..services.investor_conferences import clean_points

Base = declarative_base()


class InvestorConference(Base):
    __tablename__ = "maya_sawa_investor_conferences"
    __table_args__ = (UniqueConstraint("code", "held_on", "deck_zh", name="uq_investor_conference"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(Text, nullable=False, index=True)
    name = Column(Text)
    held_on = Column(Date, nullable=False, index=True)
    time_text = Column(Text)
    place = Column(Text)
    summary = Column(Text)            # MOPS 擇要訊息, links and meeting codes removed
    results_call = Column(Boolean, nullable=False, default=False)  # quarterly results, not a broker forum
    deck_zh = Column(Text, nullable=False, default="")
    deck_en = Column(Text)
    key_points = Column(Text)         # Gemini reading of the deck; null until summarised
    key_points_model = Column(Text)
    summarised_at = Column(DateTime(timezone=True))
    fetched_at = Column(DateTime(timezone=True), nullable=False)


def _row(r: InvestorConference) -> dict:
    return {"code": r.code, "name": r.name, "heldOn": r.held_on, "time": r.time_text, "place": r.place, "summary": r.summary,
            "resultsCall": bool(r.results_call), "deckZh": r.deck_zh or None, "deckEn": r.deck_en, "keyPoints": clean_points(r.key_points),
            "summarisedAt": r.summarised_at}


class InvestorConferenceDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def upsert(self, rows: list[dict], now: datetime | None = None) -> int:
        """Insert conferences not seen before; never overwrite key points already written. Returns how many were new."""
        if not self.sessions:
            raise RuntimeError("Investor conference database unavailable")
        now = now or datetime.now(timezone.utc)
        added = 0
        with self.sessions.begin() as session:
            for row in rows:
                existing = session.query(InvestorConference).filter_by(
                    code=row["code"], held_on=row["heldOn"], deck_zh=row.get("deckZh") or "").one_or_none()
                if existing:
                    existing.summary, existing.place, existing.time_text = row.get("summary"), row.get("place"), row.get("time")
                    existing.results_call, existing.deck_en, existing.fetched_at = bool(row.get("resultsCall")), row.get("deckEn"), now
                    continue
                session.add(InvestorConference(
                    code=row["code"], name=row.get("name"), held_on=row["heldOn"], time_text=row.get("time"), place=row.get("place"),
                    summary=row.get("summary"), results_call=bool(row.get("resultsCall")), deck_zh=row.get("deckZh") or "",
                    deck_en=row.get("deckEn"), fetched_at=now))
                added += 1
        return added

    def pending_decks(self, on_or_before: date, limit: int = 5) -> list[dict]:
        """Held conferences whose deck has not been read yet, newest first."""
        if not self.sessions:
            return []
        with self.sessions() as session:
            rows = (session.query(InvestorConference)
                    .filter(InvestorConference.key_points.is_(None), InvestorConference.deck_zh != "",
                            InvestorConference.held_on <= on_or_before)
                    .order_by(InvestorConference.held_on.desc()).limit(limit).all())
            return [_row(r) for r in rows]

    def known_points(self, deck_zh: str) -> str | None:
        """The same deck file is often shown at several broker forums: reuse its reading."""
        if not self.sessions or not deck_zh:
            return None
        with self.sessions() as session:
            row = (session.query(InvestorConference.key_points)
                   .filter(InvestorConference.deck_zh == deck_zh, InvestorConference.key_points.isnot(None)).first())
            return row[0] if row else None

    def save_points(self, code: str, held_on: date, deck_zh: str, points: str, model: str) -> None:
        if not self.sessions:
            raise RuntimeError("Investor conference database unavailable")
        with self.sessions.begin() as session:
            row = session.query(InvestorConference).filter_by(code=code, held_on=held_on, deck_zh=deck_zh).one()
            row.key_points, row.key_points_model, row.summarised_at = points, model, datetime.now(timezone.utc)

    def for_code(self, code: str, limit: int = 6) -> list[dict]:
        if not self.sessions:
            return []
        with self.sessions() as session:
            rows = (session.query(InvestorConference).filter_by(code=code)
                    .order_by(InvestorConference.held_on.desc()).limit(limit).all())
            return [_row(r) for r in rows]


def _default_db():
    from .market_dashboard_db import market_dashboard_db
    return InvestorConferenceDatabase(market_dashboard_db.engine)


investor_conference_db = _default_db()

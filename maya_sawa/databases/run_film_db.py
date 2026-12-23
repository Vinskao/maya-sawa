"""Finished share videos of runs, so nobody has to make the same one twice (ty-multiverse-frontend docs/RUN_SHARING.md)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, LargeBinary, Text, delete, select
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()
KEEP = 30   # about 15 MB each; an older one is made again when somebody asks for it


class RunFilm(Base):
    __tablename__ = "maya_sawa_run_film"
    run_id = Column(Text, primary_key=True)
    lang = Column(Text, primary_key=True)
    version = Column(Text, nullable=False)   # drawing version and the run's totals: a corrected run gets a new film
    mp4 = Column(LargeBinary, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class RunFilmDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def save(self, run_id: str, lang: str, version: str, mp4: bytes) -> str:
        if not self.sessions:
            raise RuntimeError("Film storage unavailable")
        now = datetime.now(timezone.utc)
        with self.sessions.begin() as session:
            session.merge(RunFilm(run_id=run_id, lang=lang, version=version, mp4=mp4, updated_at=now))
            session.flush()
            for old in session.execute(select(RunFilm.run_id, RunFilm.lang).order_by(RunFilm.updated_at.desc()).offset(KEEP)).all():
                session.execute(delete(RunFilm).where(RunFilm.run_id == old.run_id, RunFilm.lang == old.lang))
        return now.isoformat()

    def stored(self) -> set[tuple[str, str]]:
        if not self.sessions:
            return set()
        with self.sessions() as session:
            return {(row.run_id, row.lang) for row in session.execute(select(RunFilm.run_id, RunFilm.lang))}

    def has(self, run_id: str, lang: str, version: str) -> bool:
        if not self.sessions:
            return False
        with self.sessions() as session:
            return session.scalar(select(RunFilm.lang).where(RunFilm.run_id == run_id, RunFilm.lang == lang, RunFilm.version == version)) is not None

    def read(self, run_id: str, lang: str, version: str) -> bytes | None:
        if not self.sessions:
            return None
        with self.sessions() as session:
            found = session.scalar(select(RunFilm.mp4).where(RunFilm.run_id == run_id, RunFilm.lang == lang, RunFilm.version == version))
            return bytes(found) if found else None

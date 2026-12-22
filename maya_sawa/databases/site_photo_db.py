"""Pictures the owner can replace from the site itself (the photo behind shared runs)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, LargeBinary, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class SitePhoto(Base):
    __tablename__ = "maya_sawa_site_photo"
    slot = Column(Text, primary_key=True)
    jpeg = Column(LargeBinary, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class SitePhotoDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def save(self, slot: str, jpeg: bytes) -> str:
        if not self.sessions:
            raise RuntimeError("Photo storage unavailable")
        now = datetime.now(timezone.utc)
        with self.sessions.begin() as session:
            session.merge(SitePhoto(slot=slot, jpeg=jpeg, updated_at=now))
        return now.isoformat()

    def read(self, slot: str) -> tuple[bytes, datetime] | None:
        if not self.sessions:
            return None
        with self.sessions() as session:
            row = session.get(SitePhoto, slot)
            return (bytes(row.jpeg), row.updated_at) if row else None

    def delete(self, slot: str) -> bool:
        if not self.sessions:
            raise RuntimeError("Photo storage unavailable")
        with self.sessions.begin() as session:
            row = session.get(SitePhoto, slot)
            if row:
                session.delete(row)
            return bool(row)

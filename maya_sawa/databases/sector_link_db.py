"""The sector list behind the cross-market linkage alert (docs/SECTOR_LINKAGE.md), editable through the API.

Until the first edit the table is empty and config/sector_links.json is served; the first write copies it in."""
import json
import re
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, Text
from sqlalchemy.orm import declarative_base, sessionmaker

from ..services.sector_linkage import load_sectors
from .market_dashboard_db import market_dashboard_db

Base = declarative_base()
SECTOR_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
US_SYMBOL = re.compile(r"^[A-Z]{1,6}([.-][A-Z])?$")
TW_CODE = re.compile(r"^[0-9]{4,6}[A-Z]?$")


class SectorLink(Base):
    __tablename__ = "maya_sawa_sector_link"
    id = Column(Text, primary_key=True)
    body = Column(Text, nullable=False)
    position = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


def validate_sector(sector: dict) -> dict:
    """The stored form of a sector payload; raises ValueError with the first problem found."""
    if not isinstance(sector, dict) or not SECTOR_ID.match(str(sector.get("id", ""))):
        raise ValueError("Sector id must be a lowercase slug")
    name = str(sector.get("name", "")).strip()
    if not name:
        raise ValueError("Sector needs a name")
    us, tw = sector.get("us"), sector.get("tw")
    if not isinstance(us, list) or not us or not isinstance(tw, list) or not tw:
        raise ValueError("Sector needs at least one US and one Taiwan member")
    for member in us:
        if not US_SYMBOL.match(str(member.get("symbol", ""))) or not str(member.get("name", "")).strip():
            raise ValueError(f"Invalid US member {member.get('symbol')!r}")
    for member in tw:
        code, yahoo = str(member.get("code", "")), str(member.get("yahoo", ""))
        if not TW_CODE.match(code) or not str(member.get("name", "")).strip():
            raise ValueError(f"Invalid Taiwan member {code!r}")
        if yahoo not in (f"{code}.TW", f"{code}.TWO"):
            raise ValueError(f"Member {code}: yahoo must be {code}.TW (listed) or {code}.TWO (OTC)")
    return {"id": sector["id"], "name": name,
            "us": [{"symbol": m["symbol"], "name": m["name"].strip()} for m in us],
            "tw": [{"code": m["code"], "name": m["name"].strip(), "yahoo": m["yahoo"]} for m in tw]}


class SectorLinkDatabase:
    def __init__(self, engine, defaults=load_sectors):
        self.sessions = sessionmaker(bind=engine) if engine else None
        self.defaults = defaults
        if engine:
            Base.metadata.create_all(engine)

    def list(self) -> list[dict]:
        if not self.sessions:
            return self.defaults()
        with self.sessions() as session:
            rows = session.query(SectorLink).order_by(SectorLink.position, SectorLink.id).all()
            return [json.loads(row.body) for row in rows] or self.defaults()

    def get(self, sector_id: str) -> dict | None:
        return next((s for s in self.list() if s["id"] == sector_id), None)

    def _write(self, session, sector: dict, position: int):
        session.merge(SectorLink(id=sector["id"], body=json.dumps(sector, ensure_ascii=False), position=position,
                                 updated_at=datetime.now(timezone.utc)))

    def _begin(self):
        """A write session with the bundled list copied in if nothing is stored yet."""
        if not self.sessions:
            raise RuntimeError("Sector database unavailable")
        with self.sessions.begin() as session:
            if not session.query(SectorLink).count():
                for position, sector in enumerate(self.defaults()):
                    self._write(session, sector, position)
        return self.sessions.begin()

    def save(self, sector: dict) -> dict:
        sector = validate_sector(sector)
        with self._begin() as session:
            row = session.get(SectorLink, sector["id"])
            position = row.position if row else 1 + max((r.position for r in session.query(SectorLink).all()), default=-1)
            self._write(session, sector, position)
        return sector

    def delete(self, sector_id: str) -> None:
        """Raises KeyError for an unknown id and ValueError for the last sector."""
        with self._begin() as session:
            row = session.get(SectorLink, sector_id)
            if not row:
                raise KeyError(sector_id)
            if session.query(SectorLink).count() == 1:
                raise ValueError("The last sector cannot be deleted")
            session.delete(row)


sector_link_db = SectorLinkDatabase(market_dashboard_db.engine)

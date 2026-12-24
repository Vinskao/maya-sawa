"""Issues of the data cards (docs/SHARE_CARDS.md). An issue is a snapshot: what was shared or posted never changes afterwards.
One made with a rule that turned out to be wrong (Kind.revision was raised since) counts as withdrawn: nobody sees it any more."""
import json
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import Column, DateTime, MetaData, Table, Text, insert, select, update

metadata = MetaData()
table = Table(
    "maya_sawa_share_card", metadata,
    Column("kind", Text, primary_key=True),
    Column("issue", Text, primary_key=True),
    Column("as_of", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
SHOWN = ("title", "lead", "columns", "rows", "note", "source")
KEPT = 60   # rows looked through for the newest valid issues
NEWEST = (table.c.created_at.desc(), table.c.issue.desc())


def _card(row) -> dict:
    created = row.created_at   # always written in UTC; SQLite gives it back without saying so
    return {**json.loads(row.content), "createdAt": (created if created.tzinfo else created.replace(tzinfo=timezone.utc)).isoformat()}


class ShareCardDatabase:
    def __init__(self, engine, revisions: dict[str, int] | None = None):
        self.engine, self.revisions = engine, revisions or {}
        if engine:
            metadata.create_all(engine)

    def _valid(self, kind: str, content: dict) -> bool:
        return content.get("revision", 1) >= self.revisions.get(kind, 1)

    def save(self, card: dict, now: datetime) -> bool:
        """True when this issue is new. One that exists stays as it is; only better words for its post are taken over, because
        those are not on the page and go out from here."""
        with self.engine.begin() as connection:
            where = (table.c.kind == card["kind"]) & (table.c.issue == card["issue"])
            if found := connection.execute(select(table.c.content).where(where)).scalar():
                kept = json.loads(found)
                if not self._valid(card["kind"], kept) and self._valid(card["kind"], card):
                    connection.execute(update(table).where(where).values(as_of=card["asOf"], content=json.dumps(card, ensure_ascii=False), created_at=now.astimezone(timezone.utc)))
                    return True
                if kept.get("post") != card.get("post") and all(kept.get(part) == card.get(part) for part in SHOWN):
                    connection.execute(update(table).where(where).values(content=json.dumps({**kept, "post": card["post"]}, ensure_ascii=False)))
                return False
            connection.execute(insert(table).values(kind=card["kind"], issue=card["issue"], as_of=card["asOf"],
                                                    content=json.dumps(card, ensure_ascii=False), created_at=now.astimezone(timezone.utc)))
        return True

    def read(self, kind: str, issue: str) -> dict | None:
        """One issue, or the newest with `latest`."""
        found = select(table).where(table.c.kind == kind)
        found = found.order_by(*NEWEST).limit(KEPT) if issue == "latest" else found.where(table.c.issue == issue)
        with self.engine.connect() as connection:
            return next((card for card in map(_card, connection.execute(found)) if self._valid(kind, card)), None)

    def issues(self, kind: str, limit: int = 12) -> list[str]:
        with self.engine.connect() as connection:
            rows = connection.execute(select(table.c.issue, table.c.content).where(table.c.kind == kind).order_by(*NEWEST).limit(KEPT))
            return [row.issue for row in rows if self._valid(kind, json.loads(row.content))][:limit]

    def latest(self) -> list[dict]:
        """The newest issue of every kind that has one."""
        with self.engine.connect() as connection:
            kinds = list(connection.execute(select(table.c.kind).distinct()).scalars())
        return [found for found in (self.read(kind, "latest") for kind in kinds) if found]


@lru_cache(maxsize=1)
def share_card_db() -> ShareCardDatabase:
    from ..services.share_cards import KINDS
    from .market_dashboard_db import market_dashboard_db
    return ShareCardDatabase(market_dashboard_db.engine, {kind.id: kind.revision for kind in KINDS})

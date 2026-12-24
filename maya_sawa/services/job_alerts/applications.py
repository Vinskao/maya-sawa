"""Job applications sent, copied from the private application ledger (docs/LINKEDIN_JOBS.md).

The ledger in the private skills repository stays the original. Since 2026-12-25 (owner's request) the letter and the reasoning
behind it are stored too, for the owner only. Pay and contact details never are: `private_detail` refuses them.
"""
from collections import Counter
from datetime import date, datetime, timezone
import re

from sqlalchemy import Boolean, Column, DateTime, Integer, MetaData, Table, Text, delete, insert, inspect, select, text

STATUSES = ("waiting", "progress", "closed", "withdrawn", "unknown")
ANSWERED = ("progress", "closed")
WAITING_LONG = 14  # days
FIELDS = ("applied", "company", "role", "channel", "status", "note", "letter", "resume", "updated", "pitch", "gap", "letter_text")
ADDED = ("pitch", "gap", "letter_text")  # columns the first table did not have
_PRIVATE = re.compile(r"(?:NT\$|TWD|NTD|USD|US\$)\s?\d|\d\s?萬|[\w.+-]+@[\w-]+\.\w|(?:\+?886[-\s]?|\b0)9\d{2}[-\s]?\d{3}[-\s]?\d{3}", re.IGNORECASE)

metadata = MetaData()
table = Table(
    "maya_job_application", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("applied", Text, nullable=False),
    Column("company", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("channel", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("note", Text, nullable=False),
    Column("letter", Text, nullable=False),
    Column("resume", Boolean),
    Column("updated", Text),
    *(Column(name, Text, nullable=False, server_default="") for name in ADDED),
    Column("stored_at", DateTime(timezone=True), nullable=False),
)


def private_detail(value: str) -> bool:
    """An amount of pay, an email address or a phone number."""
    return bool(_PRIVATE.search(value))


class ApplicationStore:
    def __init__(self, engine):
        self.engine = engine
        metadata.create_all(engine)
        present = {column["name"] for column in inspect(engine).get_columns(table.name)}
        for name in ADDED:
            if name not in present:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"))

    def replace(self, rows: list[dict]) -> int:
        """The ledger is written as a whole, so the table is too, in one transaction."""
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            conn.execute(delete(table))
            conn.execute(insert(table), [{**{field: row.get(field) or ("" if field in ADDED else row.get(field)) for field in FIELDS}, "stored_at": now} for row in rows])
        return len(rows)

    def list(self) -> list[dict]:
        with self.engine.connect() as conn:
            found = conn.execute(select(*(table.c[field] for field in FIELDS)).order_by(table.c.applied.desc(), table.c.id))
            return [dict(row) for row in found.mappings()]


def _rate(rows: list[dict]) -> dict:
    return {"sent": len(rows), "answered": sum(row["status"] in ANSWERED for row in rows)}


def analyse(rows: list[dict], today: date) -> dict:
    """What the applications say. The ones taken back by the applicant are counted but tell nothing about answers."""
    judged = [row for row in rows if row["status"] != "withdrawn"]
    channels = Counter(row["channel"] for row in judged)
    waiting = [{"company": row["company"], "role": row["role"], "days": (today - date.fromisoformat(row["applied"])).days}
               for row in judged if row["status"] == "waiting"]
    return {
        "total": len(rows),
        "byStatus": dict(sorted(Counter(row["status"] for row in rows).items(), key=lambda item: (-item[1], item[0]))),
        "channels": [{"channel": name, **_rate([row for row in judged if row["channel"] == name])}
                     for name, _ in sorted(channels.items(), key=lambda item: (-item[1], item[0]))],
        "withLetter": _rate([row for row in judged if row["letter"] == "saved"]),
        "withoutLetter": _rate([row for row in judged if row["letter"] != "saved"]),
        "waitingLong": sorted((item for item in waiting if item["days"] >= WAITING_LONG), key=lambda item: -item["days"]),
        "letterLost": sum(row["letter"] == "lost" for row in rows),
        "resumeMissing": sum(row["resume"] is False for row in rows),
    }

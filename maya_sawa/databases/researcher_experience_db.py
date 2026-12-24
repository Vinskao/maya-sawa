"""What each researcher learned, one row per lesson, tied to the published work it came from (docs/ANALYSIS_RESEARCHERS.md)."""
from datetime import datetime, timezone
import hashlib

from sqlalchemy import Column, DateTime, Index, MetaData, Table, Text, func, insert, inspect, select, text, update

metadata = MetaData()
table = Table(
    "maya_researcher_experience", metadata,
    Column("id", Text, primary_key=True),  # researcher + skill + source: the same work teaches the same skill once
    Column("researcher", Text, nullable=False),
    Column("skill", Text, nullable=False),
    Column("day", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("subject_en", Text, nullable=False, server_default=""),
    Column("title_zh", Text, nullable=False),
    Column("title_en", Text, nullable=False),
    Column("lesson_zh", Text, nullable=False),
    Column("lesson_en", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("created_by", Text, nullable=False),
    Index("ix_maya_researcher_experience_who", "researcher", "day"),
)


class AlreadyRecorded(Exception):
    pass


def row_id(row: dict) -> str:
    return hashlib.sha256("|".join((row["researcher"], row["skill"], row["source"])).encode()).hexdigest()[:24]


def _words(row: dict) -> dict:
    return {f"{part}{'_' + language if (part, language) != ('subject', 'zh') else ''}": row[part][language]
            for part in ("subject", "title", "lesson") for language in ("zh", "en")}


def public(row) -> dict:
    return {"id": row.id, "skill": row.skill, "day": row.day, "source": row.source,
            "subject": {"zh": row.subject, "en": row.subject_en or row.subject},
            "title": {"zh": row.title_zh, "en": row.title_en}, "lesson": {"zh": row.lesson_zh, "en": row.lesson_en}}


class ResearcherExperienceDatabase:
    def __init__(self, engine):
        self.engine = engine
        if engine:
            metadata.create_all(engine)
            if "subject_en" not in {column["name"] for column in inspect(engine).get_columns(table.name)}:
                with engine.begin() as connection:  # the first version kept the subject in one language
                    connection.execute(text(f"ALTER TABLE {table.name} ADD COLUMN subject_en TEXT NOT NULL DEFAULT ''"))

    def add(self, row: dict, editor: str) -> str:
        key = row_id(row)
        with self.engine.begin() as connection:
            if connection.execute(select(table.c.id).where(table.c.id == key)).first():
                raise AlreadyRecorded(key)
            connection.execute(insert(table).values(
                id=key, researcher=row["researcher"], skill=row["skill"], day=row["day"], source=row["source"],
                created_at=datetime.now(timezone.utc), created_by=editor, **_words(row)))
        return key

    def seed(self, rows: list[dict]) -> int:
        added = 0
        for row in rows:
            try:
                self.add(row, "seed:published-readings")
                added += 1
            except AlreadyRecorded:  # a corrected wording in the file reaches the rows it wrote, never anybody else's
                with self.engine.begin() as connection:
                    connection.execute(update(table).where(table.c.id == row_id(row), table.c.created_by.like("seed:%")).values(**_words(row)))
        return added

    def recent(self, researcher: str, skill: str | None = None, limit: int = 20) -> list[dict]:
        query = select(table).where(table.c.researcher == researcher)
        if skill:
            query = query.where(table.c.skill == skill)
        with self.engine.connect() as connection:
            return [public(row) for row in connection.execute(query.order_by(table.c.day.desc(), table.c.created_at.desc()).limit(limit))]

    def per_skill(self) -> dict[tuple[str, str], tuple[int, str]]:
        """{(researcher, skill): (how many, latest day)}"""
        query = select(table.c.researcher, table.c.skill, func.count(), func.max(table.c.day)).group_by(table.c.researcher, table.c.skill)
        with self.engine.connect() as connection:
            return {(who, skill): (count, latest) for who, skill, count, latest in connection.execute(query)}

    def written_on(self, researcher: str, day: str) -> int:
        """Lessons recorded by hand or by a routine that day; the starting experience does not count."""
        query = select(func.count()).where(table.c.researcher == researcher, table.c.day == day, ~table.c.created_by.like("seed:%"))
        with self.engine.connect() as connection:
            return connection.execute(query).scalar_one()

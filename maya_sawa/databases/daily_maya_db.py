"""Isolated daily brief proposals; only reviewed records are public."""
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import uuid

from sqlalchemy import Column, DateTime, Text, UniqueConstraint, func, inspect, update, text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class DailyMayaProposal(Base):
    __tablename__ = 'maya_sawa_daily_maya_proposal'
    __table_args__ = (UniqueConstraint('day', 'digest'),)
    id = Column(Text, primary_key=True)
    day = Column(Text, nullable=False, index=True)
    digest = Column(Text, nullable=False)
    content = Column(Text, nullable=False)
    sources = Column(Text, nullable=False)
    status = Column(Text, nullable=False)
    submitted_at = Column(DateTime(timezone=True), nullable=False)
    reviewed_at = Column(DateTime(timezone=True))
    review_note = Column(Text)
    # Public episode title (podcast feed and Learn list). Nullable: older rows have none.
    title = Column(Text)
    # Reader-facing layout of the same piece (paragraphs, headings); content stays the speech script. Nullable.
    reading = Column(Text)
    # Researcher id per content paragraph (JSON list), written by the drafter. Nullable: then the words decide.
    speakers = Column(Text)


def _row(row):
    return {'id': row.id, 'day': row.day, 'content': row.content, 'sources': json.loads(row.sources),
            'status': row.status, 'submittedAt': row.submitted_at.isoformat(),
            'reviewedAt': row.reviewed_at.isoformat() if row.reviewed_at else None,
            'reviewNote': row.review_note, 'title': row.title, 'reading': row.reading,
            'speakers': json.loads(row.speakers) if row.speakers else None}


class DailyMayaDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)
            self._add_missing_columns(engine)

    @staticmethod
    def _add_missing_columns(engine):
        # create_all never alters an existing table, so add the later columns in place.
        columns = {column['name'] for column in inspect(engine).get_columns(DailyMayaProposal.__tablename__)}
        for name in ('title', 'reading', 'speakers'):
            if name not in columns:
                with engine.begin() as connection:
                    connection.execute(text(f'ALTER TABLE {DailyMayaProposal.__tablename__} ADD COLUMN {name} TEXT'))

    def submit(self, day, content, sources, now, limit=10, title=None, reading=None, speakers=None):
        datetime.strptime(day, '%Y-%m-%d')
        if not content.strip() or len(content) > 20000 or not sources or len(sources) > 50:
            raise ValueError('Content and bounded sources required')
        source_json = json.dumps(sorted(set(sources)), ensure_ascii=False)
        # The reading version joins the digest only when present, so earlier rows keep their digests and a draft
        # rejected for its reading version can be resubmitted with the same spoken script.
        digest = hashlib.sha256((content + '\0' + source_json + ('\0' + reading if reading else '')
                                + ('\0' + ','.join(speakers) if speakers else '')).encode()).hexdigest()
        with self.sessions.begin() as session:
            # Serialize each day's submissions across PostgreSQL workers, including
            # the duplicate check and limit. SQLite is for single-process tests.
            if session.bind.dialect.name == 'postgresql':
                session.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'),
                                {'key': 'daily_maya:' + day})
            old = session.query(DailyMayaProposal).filter_by(day=day, digest=digest).first()
            if old:
                return _row(old), False
            if session.query(DailyMayaProposal).filter_by(day=day).count() >= limit:
                raise OverflowError('Daily proposal inbox is full')
            row = DailyMayaProposal(id=str(uuid.uuid4()), day=day, digest=digest, content=content,
                                    sources=source_json, status='pending', submitted_at=now, title=title,
                                    reading=reading or None, speakers=json.dumps(speakers) if speakers else None)
            session.add(row)
            session.flush()
            return _row(row), True

    def pending(self):
        with self.sessions() as session:
            rows = session.query(DailyMayaProposal).filter_by(status='pending').order_by(
                DailyMayaProposal.submitted_at).limit(100).all()
            return [_row(row) for row in rows]

    def by_status(self, status, day):
        """One day's drafts in a status (the rewrite reads the rejected ones to keep what was good), oldest first."""
        with self.sessions() as session:
            rows = session.query(DailyMayaProposal).filter_by(status=status, day=day).order_by(
                DailyMayaProposal.submitted_at).limit(20).all()
            return [_row(row) for row in rows]

    def get(self, proposal_id):
        with self.sessions() as session:
            row = session.get(DailyMayaProposal, proposal_id)
            return _row(row) if row else None

    def review(self, proposal_id, decision, note, now):
        if decision not in {'approved', 'rejected'} or not note.strip():
            raise ValueError('Decision and review note required')
        with self.sessions.begin() as session:
            changed = session.execute(update(DailyMayaProposal).where(
                DailyMayaProposal.id == proposal_id, DailyMayaProposal.status == 'pending'
            ).values(status=decision, review_note=note, reviewed_at=now)).rowcount
            return changed == 1

    def activity(self):
        """When drafts came in and when one was last decided, for the schedule board; no text."""
        def aware(value):
            return value.replace(tzinfo=value.tzinfo or timezone.utc) if value else None
        with self.sessions() as session:
            drafted = session.query(DailyMayaProposal.submitted_at).order_by(DailyMayaProposal.submitted_at.desc()).limit(20).all()
            published = session.query(func.max(DailyMayaProposal.day)).filter_by(status='approved').scalar()
            return {'drafted': [aware(at) for at, in drafted], 'published': published,
                    'reviewed': aware(session.query(func.max(DailyMayaProposal.reviewed_at)).scalar())}

    def published(self, *, day=None, limit=100):
        with self.sessions() as session:
            query = session.query(DailyMayaProposal).filter_by(status='approved')
            if day is not None:
                query = query.filter_by(day=day)
            rows = query.order_by(
                DailyMayaProposal.day.desc(), DailyMayaProposal.reviewed_at.desc()).limit(limit).all()
            return [_row(row) for row in rows]


@lru_cache(maxsize=1)
def get_daily_maya_db():
    from .market_dashboard_db import market_dashboard_db

    return DailyMayaDatabase(market_dashboard_db.engine)

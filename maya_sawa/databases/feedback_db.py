"""What readers say after finishing something (docs/FEEDBACK.md): was it useful, okay or unclear, and why.

One row is one person's answer about one thing in one channel; a second tap changes it. `visitor` is the random id the
browser made up, or for a chat a one-way code made anew for every thing, so two answers of one chat reader cannot be
connected. No account, address, page or free text is stored. Counts a platform gives us (a poll, likes) are one row with `votes`.
"""
import hashlib
import hmac
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import Column, DateTime, Integer, Text, UniqueConstraint, func, inspect, or_
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()
TAIPEI = timezone(timedelta(hours=8))
VISITOR_PATTERN = r"^[A-Za-z0-9_-]{16,64}$"
TARGET_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,79}$"
CHANNELS = ("site", "line", "threads", "facebook", "instagram", "linkedin", "youtube", "podcast", "email")
KINDS = ("reading", "stock", "macro", "research", "peer", "card", "tool", "report", "article", "video", "post", "test")
ANSWERS = ("useful", "okay", "unclear")
REASONS = ("long", "hard", "known", "wrong", "sound")   # asked only when it was not useful
LIKE = "like"                                           # read from a platform; not an answer to our question


def pseudonym(secret: str, person: str, thing: str) -> str:
    """The same person and thing always give the same code, so a changed answer stays one row; nothing else can be told from it."""
    return hmac.new(secret.encode(), f"feedback|{thing}|{person}".encode(), hashlib.sha256).hexdigest()[:32]


class Feedback(Base):
    __tablename__ = "maya_sawa_feedback"
    __table_args__ = (UniqueConstraint("visitor", "channel", "kind", "target", name="uq_feedback_visitor_channel_kind_target"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    visitor = Column(Text, nullable=False)
    channel = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    target = Column(Text, nullable=False)
    answer = Column(Text)                                   # empty: the question was shown and not answered
    reason = Column(Text)
    votes = Column(Integer, nullable=False, default=1)
    shown_at = Column(DateTime(timezone=True), nullable=False, index=True)
    answered_at = Column(DateTime(timezone=True))


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=value.tzinfo or timezone.utc) if value else None


def _text(value: datetime | None) -> str | None:
    return _aware(value).astimezone(timezone.utc).isoformat(timespec="seconds") if value else None


class FeedbackDatabase:
    VISITOR_LIMIT = 80      # new rows one reader can add in a day
    DAY_LIMIT = 5000        # new rows everybody together can add in a day

    def __init__(self, engine):
        self.engine = engine
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def _require(self):
        if not self.sessions:
            raise RuntimeError("Feedback database unavailable")

    def record(self, visitor: str, channel: str, kind: str, target: str, answer: str | None = None, reason: str | None = None,
               now: datetime | None = None) -> bool:
        """Keep that the question was shown, or the answer to it. False when a daily limit was reached and nothing was stored."""
        self._require()
        if not re.match(VISITOR_PATTERN, visitor or "") or not re.match(TARGET_PATTERN, target or ""):
            raise ValueError("Bad visitor or target")
        if channel not in CHANNELS or kind not in KINDS or (answer is not None and answer not in ANSWERS):
            raise ValueError("Unknown channel, kind or answer")
        if reason is not None and (reason not in REASONS or answer in (None, "useful")):
            raise ValueError("Unknown reason, or a reason without its answer")
        now = now or datetime.now(timezone.utc)
        with self.sessions.begin() as session:
            row = session.query(Feedback).filter_by(visitor=visitor, channel=channel, kind=kind, target=target).one_or_none()
            if row is None:
                midnight = now.astimezone(TAIPEI).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
                today = session.query(func.count(Feedback.id)).filter(Feedback.shown_at >= midnight)
                if today.filter(Feedback.visitor == visitor).scalar() >= self.VISITOR_LIMIT or today.scalar() >= self.DAY_LIMIT:
                    return False
                row = Feedback(visitor=visitor, channel=channel, kind=kind, target=target, votes=1, shown_at=now)
                session.add(row)
            if answer:
                row.answer, row.reason, row.answered_at = answer, reason, now
            return True

    def votes(self, channel: str, kind: str, target: str, post: str, answer: str, count: int, now: datetime | None = None) -> bool:
        """The current count of a poll answer or of likes on one of our posts; a later reading replaces it."""
        self._require()
        if channel not in CHANNELS or kind not in KINDS or answer not in (*ANSWERS, LIKE) or not re.match(TARGET_PATTERN, target or ""):
            raise ValueError("Unknown channel, kind or answer")
        now, visitor = now or datetime.now(timezone.utc), f"{answer}-{hashlib.sha256(post.encode()).hexdigest()[:32]}"
        with self.sessions.begin() as session:
            row = session.query(Feedback).filter_by(visitor=visitor, channel=channel, kind=kind, target=target).one_or_none()
            if row is None and count <= 0:
                return False
            if row is None:
                row = Feedback(visitor=visitor, channel=channel, kind=kind, target=target, answer=answer, votes=0, shown_at=now)
                session.add(row)
            if row.votes != count:   # an unchanged count is not news
                row.votes, row.answered_at = count, now
            return True

    def summary(self, days: int = 30, latest: int = 20, now: datetime | None = None) -> dict:
        """What came in during the last `days` days, by channel and kind, newest first."""
        self._require()
        now = now or datetime.now(timezone.utc)
        first, today = now - timedelta(days=max(1, min(days, 365))), now.astimezone(TAIPEI).date()
        with self.sessions() as session:
            real = session.query(Feedback).filter(Feedback.kind != "test")
            rows = real.filter(or_(Feedback.shown_at >= first, Feedback.answered_at >= first)).all()
            last = real.filter(Feedback.answered_at.isnot(None)).order_by(Feedback.answered_at.desc()).first()
            test = session.query(func.max(Feedback.answered_at)).filter(Feedback.kind == "test").scalar()
        groups, seen = {}, {}
        answered_today = 0
        for row in rows:
            key = (row.channel, row.kind)
            group = groups.setdefault(key, {"channel": row.channel, "kind": row.kind, "shown": 0, "answered": 0, **dict.fromkeys(ANSWERS, 0), "likes": 0, "lastAt": None})
            at = _aware(row.answered_at)
            seen[key] = max(seen.get(key) or _aware(row.shown_at), at or _aware(row.shown_at))
            if at:
                group["lastAt"] = max(filter(None, (group["lastAt"], _text(at))))
            if row.answer == LIKE:
                group["likes"] += row.votes
                continue
            group["shown"] += row.votes
            if row.answer:
                group["answered"] += row.votes
                group[row.answer] += row.votes
                answered_today += row.votes if at.astimezone(TAIPEI).date() == today else 0
        ordered = [groups[key] for key in sorted(groups, key=lambda key: seen[key], reverse=True)]
        newest = sorted((row for row in rows if row.answer), key=lambda row: (_aware(row.answered_at), row.id), reverse=True)[:latest]
        return {"groups": ordered,
                "latest": [{"channel": row.channel, "kind": row.kind, "target": row.target, "answer": row.answer, "reason": row.reason,
                            "votes": row.votes, "at": _text(row.answered_at)} for row in newest],
                "totals": {"shown": sum(group["shown"] for group in ordered), "answered": sum(group["answered"] for group in ordered),
                           "today": answered_today, "lastAt": _text(last.answered_at) if last else None},
                "lastTest": _text(test)}

    def row_count(self) -> int:
        self._require()
        with self.sessions() as session:
            return int(session.query(func.count(Feedback.id)).scalar() or 0)

    def columns(self) -> list[str]:
        self._require()
        return [column["name"] for column in inspect(self.engine).get_columns(Feedback.__tablename__)]


def _default_db():
    from .market_dashboard_db import market_dashboard_db
    return FeedbackDatabase(market_dashboard_db.engine)


feedback_db = _default_db()

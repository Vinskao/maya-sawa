"""PostgreSQL persistence for report PDFs, text chunks, embeddings, and extracted claims."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from .market_dashboard_db import market_dashboard_db

Base = declarative_base()

_PAGE_MARKER = re.compile(r"=====PAGE (\d+)=====")
COLLECTOR_UPLOADER = "telegram-collector"  # reports made from public Telegram posts
COLLECTOR_LISTED_PER_CHANNEL = 10  # the report list shows only the latest posts of each channel; the rest stay data


class MarketReport(Base):
    __tablename__ = "maya_sawa_market_reports"
    id = Column(Text, primary_key=True, default=lambda: str(uuid4()))
    title = Column(Text, nullable=False)
    publisher = Column(Text, nullable=False, default="")
    published_at = Column(Date)
    received_at = Column(DateTime(timezone=True), nullable=False)
    uploaded_by = Column(Text, nullable=False, index=True)
    sha256 = Column(Text, nullable=False, unique=True, index=True)
    page_count = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    visibility = Column(Text, nullable=False, default="public")
    status = Column(Text, nullable=False, default="extracted")
    failure_reason = Column(Text)
    pdf = Column(LargeBinary, nullable=False)
    source_url = Column(Text)  # where a non-PDF source (a Telegram post) can be read, e.g. https://t.me/ieobserve/2312
    chunks = relationship(
        "MarketReportChunk", cascade="all, delete-orphan", passive_deletes=True
    )
    claims = relationship(
        "MarketReportClaim", cascade="all, delete-orphan", passive_deletes=True
    )


class MarketReportChunk(Base):
    __tablename__ = "maya_sawa_market_report_chunks"
    id = Column(Text, primary_key=True, default=lambda: str(uuid4()))
    report_id = Column(
        Text,
        ForeignKey("maya_sawa_market_reports.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page = Column(Integer, nullable=False)
    seq = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    embedding = Column(Vector(1536).with_variant(JSON(), "sqlite"), nullable=False)
    __table_args__ = (
        UniqueConstraint("report_id", "page", "seq"),
        Index(
            "ix_market_report_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class MarketReportClaim(Base):
    __tablename__ = "maya_sawa_market_report_claims"
    id = Column(Text, primary_key=True, default=lambda: str(uuid4()))
    report_id = Column(
        Text,
        ForeignKey("maya_sawa_market_reports.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page = Column(Integer, nullable=False)
    segment = Column(Text, nullable=False)
    codes = Column(
        ARRAY(Text).with_variant(JSON(), "sqlite"), nullable=False, default=list
    )
    dimension = Column(Text, nullable=False)
    direction = Column(Text, nullable=False)
    claim = Column(Text, nullable=False)
    evidence = Column(Text, nullable=False)
    narrative_type = Column(Text)
    narrative_reference = Column(Text)
    as_of = Column(Date)
    extracted_by = Column(Text)
    extracted_at = Column(DateTime(timezone=True))


class MarketReportsDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            # pgvector is preinstalled in production; create tables after enabling its SQLAlchemy type.
            Base.metadata.create_all(engine)
            if engine.dialect.name == "postgresql":  # create_all does not add columns to an existing table
                with engine.begin() as connection:
                    connection.execute(sql_text("ALTER TABLE maya_sawa_market_reports ADD COLUMN IF NOT EXISTS source_url text"))
                    connection.execute(sql_text(
                        "ALTER TABLE maya_sawa_market_report_claims "
                        "ADD COLUMN IF NOT EXISTS narrative_type text, "
                        "ADD COLUMN IF NOT EXISTS narrative_reference text"
                    ))

    def ingest(
        self,
        *,
        title,
        publisher,
        published_at,
        visibility,
        uploaded_by,
        digest,
        pdf,
        pages,
        chunks,
        vectors,
    ):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        try:
            with self.sessions.begin() as session:
                existing = session.query(MarketReport).filter_by(sha256=digest).first()
                if existing:
                    return self.public_report(existing), True
                report = MarketReport(
                    title=title,
                    publisher=publisher,
                    published_at=published_at,
                    received_at=datetime.now(timezone.utc),
                    uploaded_by=uploaded_by,
                    sha256=digest,
                    page_count=len(pages),
                    text="\n\n".join(
                        f"=====PAGE {i}=====\n{text}" for i, text in enumerate(pages, 1)
                    ),
                    visibility=visibility,
                    status="embedded",
                    pdf=pdf,
                )
                session.add(report)
                session.flush()
                for chunk, vector in zip(chunks, vectors, strict=True):
                    session.add(
                        MarketReportChunk(
                            report_id=report.id,
                            page=chunk["page"],
                            seq=chunk["seq"],
                            text=chunk["text"],
                            embedding=vector,
                        )
                    )
                report.status = "claims_pending"
                session.flush()
                return self.public_report(report), False
        except IntegrityError:
            duplicate = self.find_by_digest(digest)
            if duplicate:
                return duplicate, True
            raise

    def save_queued(
        self,
        *,
        title,
        publisher,
        published_at,
        visibility,
        uploaded_by,
        digest,
        pdf,
        received_at=None,
    ):
        """Persist an uploaded PDF before extraction so the API can return immediately.

        received_at is the caller's clock (the daily upload limit counts by it); defaults to now.
        """
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        try:
            with self.sessions.begin() as session:
                existing = session.query(MarketReport).filter_by(sha256=digest).first()
                if existing:
                    return {
                        **self.public_report(existing),
                        "uploaded_by": existing.uploaded_by,
                    }, True
                report = MarketReport(
                    title=title,
                    publisher=publisher,
                    published_at=published_at,
                    received_at=received_at or datetime.now(timezone.utc),
                    uploaded_by=uploaded_by,
                    sha256=digest,
                    page_count=0,
                    text="",
                    visibility=visibility,
                    status="queued",
                    pdf=pdf,
                )
                session.add(report)
                session.flush()
                return {**self.public_report(report), "uploaded_by": uploaded_by}, False
        except IntegrityError:
            duplicate = self.find_by_digest(digest)
            if duplicate:
                return duplicate, True
            raise

    def count_uploads_since(self, uploaded_by: str, since: datetime) -> int:
        """How many reports this person has uploaded since a moment (the daily limit for members)."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            return session.query(MarketReport).filter(MarketReport.uploaded_by == uploaded_by, MarketReport.received_at >= since).count()

    def review_queue(self) -> list[dict]:
        """Member uploads held for the owner: private to the uploader (visibility "owner") and processed (awaiting_review)."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            rows = (session.query(MarketReport)
                    .filter(MarketReport.visibility == "owner", MarketReport.status == "awaiting_review",
                            MarketReport.uploaded_by != COLLECTOR_UPLOADER)
                    .order_by(MarketReport.received_at.asc()).all())
            return [{"id": row.id, "title": row.title, "publisher": row.publisher, "page_count": row.page_count,
                     "status": row.status, "received_at": row.received_at.isoformat() if row.received_at else None,
                     "published_at": row.published_at.isoformat() if row.published_at else None, "uploaded_by": row.uploaded_by}
                    for row in rows]

    def set_review(self, report_id: str, decision: str):
        """Apply the owner's decision to a report awaiting review. Returns (outcome, uploaded_by, status) where outcome is
        "ok", "missing" or "conflict" (not waiting for review, e.g. already decided)."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if report is None:
                return "missing", None, None
            if report.visibility != "owner" or report.status != "awaiting_review":
                return "conflict", report.uploaded_by, report.status
            if decision == "approve":
                report.visibility, report.status = "public", "claims_pending"   # published, and now in the claim extraction queue
            else:
                report.status = "rejected"                                      # stays private to the uploader
            return "ok", report.uploaded_by, report.status

    def set_upload_status(self, report_id, status, failure_reason=None):
        """Update the durable status of an upload handled by the backend worker."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report:
                return False
            report.status = status
            report.failure_reason = failure_reason[:1000] if failure_reason else None
            return True

    def update_upload_extracted(self, report_id, pages):
        """Save extracted text on an already queued report."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report:
                return False
            report.page_count = len(pages)
            report.text = self._page_text(pages)
            report.status = "extracted"
            report.failure_reason = None
            return True

    def set_upload_page_count(self, report_id, page_count):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report:
                return False
            report.page_count = page_count
            return True

    @staticmethod
    def _page_text(pages):
        return "\n\n".join(
            f"=====PAGE {i}=====\n{text}" for i, text in enumerate(pages, 1)
        )

    def save_extracted(
        self,
        *,
        title,
        publisher,
        published_at,
        visibility,
        uploaded_by,
        digest,
        pdf,
        pages,
        source_url=None,
        status="claims_pending",
    ):
        """Persist readable source text before optional vectorization can fail."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        try:
            with self.sessions.begin() as session:
                report = session.query(MarketReport).filter_by(sha256=digest).first()
                if report:
                    return {
                        **self.public_report(report),
                        "uploaded_by": report.uploaded_by,
                    }, True
                report = MarketReport(
                    title=title,
                    publisher=publisher,
                    published_at=published_at,
                    received_at=datetime.now(timezone.utc),
                    uploaded_by=uploaded_by,
                    sha256=digest,
                    page_count=len(pages),
                    text=self._page_text(pages),
                    visibility=visibility,
                    status=status,
                    pdf=pdf,
                    source_url=source_url,
                )
                session.add(report)
                session.flush()
                return self.public_report(report), False
        except IntegrityError:
            duplicate = self.find_by_digest(digest)
            if duplicate:
                return duplicate, True
            raise

    def add_chunks(self, report_id, chunks, vectors):
        """Store semantic chunks when vectors are available; claims do not depend on this."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report:
                raise ValueError("Report not found")
            if len(chunks) != len(vectors):
                raise ValueError("Each semantic chunk must have one embedding")
            for chunk, vector in zip(chunks, vectors, strict=True):
                session.add(
                    MarketReportChunk(
                        report_id=report_id,
                        page=chunk["page"],
                        seq=chunk["seq"],
                        text=chunk["text"],
                        embedding=vector,
                    )
                )

    def find_by_digest(self, digest):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            report = session.query(MarketReport).filter_by(sha256=digest).first()
            if not report:
                return None
            return {**self.public_report(report), "uploaded_by": report.uploaded_by}

    def save_failed(
        self,
        *,
        title,
        publisher,
        published_at,
        visibility,
        uploaded_by,
        digest,
        pdf,
        reason,
        page_count=0,
        pages=None,
    ):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.query(MarketReport).filter_by(sha256=digest).first()
            if not report:
                report = MarketReport(
                    title=title,
                    publisher=publisher,
                    published_at=published_at,
                    received_at=datetime.now(timezone.utc),
                    uploaded_by=uploaded_by,
                    sha256=digest,
                    page_count=len(pages) if pages is not None else page_count,
                    text="\n\n".join(
                        f"=====PAGE {i}=====\n{text}"
                        for i, text in enumerate(pages or [], 1)
                    ),
                    visibility=visibility,
                    status="failed",
                    failure_reason=reason,
                    pdf=pdf,
                )
                session.add(report)
                session.flush()
            return {**self.public_report(report), "uploaded_by": report.uploaded_by}

    def fail_by_digest(self, digest, reason):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.query(MarketReport).filter_by(sha256=digest).first()
            if report:
                report.status = "failed"
                report.failure_reason = reason[:1000]

    def delete_owned(self, report_id, owner):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report or report.uploaded_by != owner:
                return False
            session.delete(report)
            return True

    def delete_failed_owned(self, report_id, owner):
        """Remove an owned failed row so the same PDF can be ingested again."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = (
                session.query(MarketReport)
                .filter_by(id=report_id, uploaded_by=owner, status="failed")
                .first()
            )
            if not report:
                return False
            session.delete(report)
            return True

    def public_pending_claim_ids(self):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            rows = session.query(MarketReport.id).filter(
                MarketReport.visibility == "public",
                (MarketReport.status == "claims_pending") | (
                    (MarketReport.status == "failed") & (MarketReport.page_count > 0) & (MarketReport.text != "")
                ),
            # Newest first, chosen sources and uploads before channel posts: a run reads about ten, so oldest-first left
            # this week's reports waiting behind backlog posts (2026-12-23: 195 queued, 47 of them from 2020).
            ).order_by(MarketReport.uploaded_by == COLLECTOR_UPLOADER,
                       func.coalesce(MarketReport.published_at, date(1970, 1, 1)).desc(), MarketReport.received_at.desc()).all()
            return [{"id": row.id} for row in rows]

    def source_lines(self, source_url: str) -> set[str]:
        """Every line any stored version of a web source has shown."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            texts = session.query(MarketReport.text).filter(MarketReport.source_url == source_url).all()
        return {line.strip() for (text,) in texts for line in (text or "").splitlines()}

    def archive_superseded(self, uploader: str) -> int:
        """Of several waiting versions of one source page only the newest is worth reading; the others are parked."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            rows = (session.query(MarketReport).filter(MarketReport.uploaded_by == uploader, MarketReport.status == "claims_pending",
                    MarketReport.source_url.isnot(None)).order_by(MarketReport.received_at.desc()).all())
            seen, parked = set(), 0
            for row in rows:
                if row.source_url in seen:
                    row.status = "archived"
                    parked += 1
                seen.add(row.source_url)
            return parked

    def report_codes(self, days: int | None = None) -> set[str]:
        """Stock codes that at least one public, ready report (of the last `days` days) makes a claim about."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            rows = (
                session.query(MarketReportClaim.codes)
                .join(MarketReport)
                .filter(MarketReport.visibility == "public", MarketReport.status == "ready",
                        *([MarketReport.published_at >= date.today() - timedelta(days=days)] if days else []))
                .all()
            )
        return {str(code) for (codes,) in rows for code in (codes or [])}

    def pending_claims(self):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            return [
                {
                    "id": row.id,
                    "title": row.title,
                    "publisher": row.publisher,
                    "published_at": (
                        row.published_at.isoformat() if row.published_at else None
                    ),
                    "page_count": row.page_count,
                    "text": row.text,
                }
                for row in session.query(MarketReport)
                .filter(
                    (MarketReport.status == "claims_pending")
                    | (
                        (MarketReport.status == "failed")
                        & (MarketReport.page_count > 0)
                        & (MarketReport.text != "")
                    )
                )
                .order_by(MarketReport.received_at)
                .all()
            ]

    def list_claims(self, code=None, segment=None, since=None):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            query = (
                session.query(MarketReportClaim, MarketReport)
                .join(MarketReport)
                .filter(
                    MarketReport.visibility == "public", MarketReport.status == "ready"
                )
            )
            if code:
                query = query.filter(MarketReportClaim.codes.contains([code]))
            if segment:
                query = query.filter(MarketReportClaim.segment == segment)
            if since:
                query = query.filter(MarketReportClaim.as_of >= since)
            return [
                {
                    "report_id": report.id,
                    "title": report.title,
                    "publisher": report.publisher,
                    "published_at": (
                        report.published_at.isoformat() if report.published_at else None
                    ),
                    "page": claim.page,
                    "segment": claim.segment,
                    "codes": claim.codes,
                    "dimension": claim.dimension,
                    "direction": claim.direction,
                    "narrative_type": claim.narrative_type,
                    "narrative_reference": claim.narrative_reference,
                    "claim": claim.claim,
                    "evidence": claim.evidence,
                    "as_of": claim.as_of.isoformat() if claim.as_of else None,
                    "received_at": report.received_at.isoformat(),
                    "source_url": report.source_url,
                }
                for claim, report in query.order_by(MarketReport.received_at.desc())
                .limit(500)
                .all()
            ]

    def search_chunks(
        self, vector, *, code=None, segment=None, limit=10, include_private=False
    ):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        distance = MarketReportChunk.embedding.cosine_distance(vector)
        with self.sessions() as session:
            query = (
                session.query(
                    MarketReportChunk, MarketReport, distance.label("distance")
                )
                .join(MarketReport)
                .filter(MarketReport.status == "ready")
            )
            if not include_private:
                query = query.filter(MarketReport.visibility == "public")
            if segment:
                query = query.filter(
                    MarketReport.claims.any(MarketReportClaim.segment == segment)
                )
            if code:
                query = query.filter(
                    MarketReport.claims.any(MarketReportClaim.codes.contains([code]))
                )
            return [
                {
                    "report_id": report.id,
                    "title": report.title,
                    "publisher": report.publisher,
                    "published_at": (
                        report.published_at.isoformat() if report.published_at else None
                    ),
                    "page": chunk.page,
                    "text": chunk.text,
                    "distance": float(dist),
                }
                for chunk, report, dist in query.order_by(distance).limit(limit).all()
            ]

    def search_text(self, q: str, limit: int = 200) -> list[dict]:
        """Keyword search over the whole text of public reports: every word must appear (case-insensitive)."""
        terms = [term for term in q.lower().split() if term][:8]
        if not terms:
            return []
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            query = session.query(MarketReport.id, MarketReport.text, MarketReport.title, MarketReport.publisher,
                                  MarketReport.published_at, MarketReport.source_url).filter(
                MarketReport.visibility == "public",
                MarketReport.status.notin_(["failed", "digest", "archived"]),
            )
            for term in terms:
                escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                query = query.filter(func.lower(MarketReport.text).like(f"%{escaped}%", escape="\\"))
            rows = query.order_by(MarketReport.received_at.desc()).limit(limit).all()
        results = []
        for report_id, body, title, publisher, published_at, source_url in rows:
            at = body.lower().find(terms[0])
            markers = _PAGE_MARKER.findall(body[:at])
            snippet = _PAGE_MARKER.sub(" ", body[max(0, at - 60):at + len(terms[0]) + 100])
            results.append({"report_id": report_id, "title": title, "publisher": publisher,
                            "published_at": published_at.isoformat() if published_at else None,
                            "source_url": source_url, "page": int(markers[-1]) if markers else 1,
                            "snippet": " ".join(snippet.split())})
        return results

    def page_count(self, report_id):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            row = session.get(MarketReport, report_id)
            if not row:
                raise ValueError("Report not found")
            return row.page_count

    def replace_claims(self, report_id, claims, extracted_by, *, require_pending=False):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report:
                return False
            if require_pending and not self._claim_queue_eligible(report):
                return False
            report.claims.clear()
            extracted_at = datetime.now(timezone.utc)
            for claim in claims:
                report.claims.append(
                    MarketReportClaim(
                        page=claim["page"],
                        segment=claim["segment"],
                        codes=claim["codes"],
                        dimension=claim["dimension"],
                        direction=claim["direction"],
                        claim=claim["claim"],
                        evidence=claim["evidence"],
                        narrative_type=claim.get("narrative_type"),
                        narrative_reference=claim.get("narrative_reference"),
                        as_of=(
                            date.fromisoformat(claim["as_of"])
                            if claim.get("as_of")
                            else None
                        ),
                        extracted_by=extracted_by,
                        extracted_at=extracted_at,
                    )
                )
            report.status = "ready"
            report.failure_reason = None
            return True

    @staticmethod
    def _claim_queue_eligible(report):
        return report.visibility == "public" and (
            report.status == "claims_pending"
            or (report.status == "failed" and report.page_count > 0 and bool(report.text))
        )

    @staticmethod
    def public_report(report):
        return {
            "id": report.id,
            "title": report.title,
            "publisher": report.publisher,
            "published_at": (
                report.published_at.isoformat() if report.published_at else None
            ),
            "received_at": report.received_at.isoformat(),
            "source_url": report.source_url,
            "page_count": report.page_count,
            "visibility": report.visibility,
            "status": report.status,
            "failure_reason": report.failure_reason if report.status != "ready" else None,
            "text": report.text,
            "sha256": report.sha256,
            "claim_count": len(report.claims) if report.claims is not None else 0,
            "claims": [
                {
                    "page": c.page,
                    "segment": c.segment,
                    "codes": c.codes,
                    "dimension": c.dimension,
                    "direction": c.direction,
                    "narrative_type": c.narrative_type,
                    "narrative_reference": c.narrative_reference,
                    "claim": c.claim,
                    "evidence": c.evidence,
                }
                for c in report.claims
            ],
        }

    def list_reports(self, owner: str | None):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            query = session.query(MarketReport).filter(MarketReport.uploaded_by != COLLECTOR_UPLOADER)
            if owner:
                query = query.filter(
                    (MarketReport.visibility == "public")
                    | (MarketReport.uploaded_by == owner)
                )
            else:
                query = query.filter(MarketReport.visibility == "public")
            listed = [
                {**self.public_report(row), "uploaded_by": row.uploaded_by}
                for row in query.order_by(MarketReport.received_at.desc()).all()
            ]
            posts = (
                session.query(MarketReport)
                .filter(
                    MarketReport.uploaded_by == COLLECTOR_UPLOADER,
                    MarketReport.visibility == "public",
                    MarketReport.status.notin_(["failed", "digest", "archived"]),  # a digest is only an index of its articles
                )
                .order_by(MarketReport.published_at.desc(), MarketReport.received_at.desc())
                .all()
            )
            taken: dict[str, int] = {}
            for row in posts:  # newest first, whatever their status or claim count, so a channel is never silently absent
                if taken.get(row.publisher, 0) >= COLLECTOR_LISTED_PER_CHANNEL:
                    continue
                taken[row.publisher] = taken.get(row.publisher, 0) + 1
                listed.append({**self.public_report(row), "uploaded_by": row.uploaded_by})
            return listed

    def get_report(self, report_id: str, *, include_pdf=False):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            report = session.get(MarketReport, report_id)
            return (
                (
                    self.public_report(report),
                    bytes(report.pdf) if include_pdf else None,
                    report.uploaded_by,
                )
                if report
                else None
            )

    def oldest_post_id(self, channel: str):
        """Smallest Telegram post id recorded for a channel, or None."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        prefix = f"https://t.me/{channel}/"
        with self.sessions() as session:
            urls = [row[0] for row in session.query(MarketReport.source_url).filter(MarketReport.source_url.like(f"{prefix}%")).all()]
        ids = [int(url[len(prefix):]) for url in urls if url[len(prefix):].isdigit()]
        return min(ids) if ids else None

    def collector_summary(self) -> list[dict]:
        """Per channel: how many posts are stored, in which status, how many produced claims, and the date range."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions() as session:
            rows = session.query(MarketReport).filter(MarketReport.uploaded_by == COLLECTOR_UPLOADER).all()
            channels: dict[str, dict] = {}
            for row in rows:
                item = channels.setdefault(row.publisher, {"publisher": row.publisher, "posts": 0, "statuses": {}, "visibility": {}, "withClaims": 0, "dates": []})
                item["posts"] += 1
                item["visibility"][row.visibility] = item["visibility"].get(row.visibility, 0) + 1
                item["statuses"][row.status] = item["statuses"].get(row.status, 0) + 1
                item["withClaims"] += 1 if row.claims else 0
                if row.published_at:
                    item["dates"].append(row.published_at.isoformat())
            return [{"publisher": item["publisher"], "posts": item["posts"], "statuses": item["statuses"], "visibility": item["visibility"], "withClaims": item["withClaims"],
                     "oldest": min(item["dates"], default=None), "newest": max(item["dates"], default=None)}
                    for item in sorted(channels.values(), key=lambda value: value["publisher"])]

    def archive_backlog_before(self, channel: str, cutoff) -> int:
        """Old posts of an age-limited channel will never be extracted: park them (status "archived") instead of releasing them."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            rows = session.query(MarketReport).filter(
                MarketReport.uploaded_by == COLLECTOR_UPLOADER, MarketReport.status == "backlog",
                MarketReport.source_url.like(f"https://t.me/{channel}/%"), MarketReport.published_at < cutoff).all()
            for row in rows:
                row.status = "archived"
            return len(rows)

    def set_status_by_digest(self, digest: str, status: str) -> None:
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.query(MarketReport).filter_by(sha256=digest).first()
            if report:
                report.status = status

    def make_collector_posts_public(self) -> int:
        """Posts collected from public channels are public; the first collector version stored them owner-only and a known
        post is never rewritten, so those rows stayed invisible. Idempotent."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            rows = session.query(MarketReport).filter(MarketReport.uploaded_by == COLLECTOR_UPLOADER, MarketReport.visibility != "public").all()
            for row in rows:
                row.visibility = "public"
            return len(rows)

    def promote_latest_per_channel(self, per_channel: int) -> int:
        """Queue the newest `per_channel` backlog posts of every channel: those are the ones the report list shows."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            rows = (session.query(MarketReport).filter(MarketReport.uploaded_by == COLLECTOR_UPLOADER, MarketReport.status != "failed")
                    .order_by(MarketReport.published_at.desc(), MarketReport.received_at.desc()).all())
            seen: dict[str, int] = {}
            released = 0
            for row in rows:
                seen[row.publisher] = seen.get(row.publisher, 0) + 1
                if seen[row.publisher] <= per_channel and row.status == "backlog":
                    row.status = "claims_pending"
                    released += 1
            return released

    def promote_backlog(self, limit: int) -> int:
        """Queue up to `limit` backlog reports (newest first) for the claim-extraction routine."""
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            rows = (session.query(MarketReport).filter(MarketReport.status == "backlog")
                    .order_by(MarketReport.published_at.desc(), MarketReport.received_at.desc()).limit(limit).all())
            for row in rows:
                row.status = "claims_pending"
            return len(rows)

    def delete(self, report_id: str):
        if not self.sessions:
            raise RuntimeError("Market reports database unavailable")
        with self.sessions.begin() as session:
            report = session.get(MarketReport, report_id)
            if not report:
                return False
            session.delete(report)
            return True


market_reports_db = MarketReportsDatabase(market_dashboard_db.engine)

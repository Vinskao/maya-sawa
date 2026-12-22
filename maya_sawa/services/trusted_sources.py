"""Official documents the owner chose as research sources, fetched every day and kept as public library reports.

Each entry is one fixed https URL on its own allowed host (a registry in this file, never a URL taken from a request or from
page text). A page is fetched with the service's own User-Agent, redirects may only land on an allowed host, the text goes
through the same screening as uploaded PDFs, and the result is stored like any other report (status `claims_pending`), so the
usual claim extraction and review pick it up. A changed page becomes a new report; an unchanged one is recognised by digest.
Adding a source is a code change plus a test, on purpose: the list is the trust decision.
"""
import hashlib
import html
import logging
import re
from datetime import date, datetime, timezone
from urllib.parse import urlsplit

import httpx

from .market_reports import extract_pdf_pages
from .report_security import review_report_pages

logger = logging.getLogger(__name__)

TRUSTED_UPLOADER = "trusted-sources"
USER_AGENT = "maya-sawa-source-reader (+https://tymultiverse.cc)"  # says who it is; no browser disguise
MAX_BYTES = 30 * 1024 * 1024
MIN_TEXT = 200
PAGE_CHARS = 8000
NEWS_LINE = 25  # a shorter new line is a menu entry
STAMP = re.compile(r"(?:Updated|Created|Last updated:?)\s+[A-Z][a-z]+ \d{1,2}, \d{4}")

SOURCES = [
    {"key": "openai-pqc-joint-statement", "kind": "html", "hosts": ("openai.com",), "publisher": "OpenAI（聯合聲明）",
     "title": "Joint statement on transition to post-quantum cryptography",
     "url": "https://openai.com/index/joint-statement-post-quantum-cryptography/"},
    {"key": "nist-ir-8547", "kind": "pdf", "hosts": ("nist.gov",), "publisher": "NIST",
     "title": "NIST IR 8547: Transition to Post-Quantum Cryptography Standards",
     "url": "https://nvlpubs.nist.gov/nistpubs/ir/2026/NIST.IR.8547.pdf"},
    {"key": "nist-pqc-project", "kind": "html", "hosts": ("nist.gov",), "publisher": "NIST CSRC",
     "title": "NIST Post-Quantum Cryptography project",
     "url": "https://csrc.nist.gov/projects/post-quantum-cryptography"},
]


def allowed_url(url: str, hosts) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == name or host.endswith("." + name) for name in hosts)


def html_text(page: str) -> str:
    """Readable text of a page: scripts, styles, navigation, header and footer removed; blank lines collapsed."""
    for tag in ("script", "style", "nav", "header", "footer", "noscript", "svg", "form"):
        page = re.sub(rf"<{tag}\b[^>]*>.*?</{tag}>", " ", page, flags=re.S | re.I)
    page = re.sub(r"<!--.*?-->", " ", page, flags=re.S)
    page = re.sub(r"</(p|div|h[1-6]|li|tr|section|article|br)\s*>|<br\s*/?>", "\n", page, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def fetch_source(source: dict, client=None):
    """The page text (html) or bytes (pdf). Only the registered URL, and only redirects within the allowed hosts."""
    if not allowed_url(source["url"], source["hosts"]):
        raise ValueError("source url is not allowed")
    own = client is None
    client = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True)
    try:
        response = client.get(source["url"])
        response.raise_for_status()
        if not allowed_url(str(response.url), source["hosts"]):
            raise ValueError("redirected outside the allowed hosts")
        if len(response.content) > MAX_BYTES:
            raise ValueError("document too large")
        return response.content if source["kind"] == "pdf" else response.text
    finally:
        if own:
            client.close()


def _pages(source: dict, content) -> list[str]:
    if source["kind"] == "pdf":
        return extract_pdf_pages(content)
    text = html_text(content)
    return [text[i:i + PAGE_CHARS] for i in range(0, len(text), PAGE_CHARS)] if len(text) >= MIN_TEXT else []


def record(db, source: dict, content, today: date) -> str:
    """'new', 'known', 'quarantined', or raises ValueError when there is nothing readable."""
    pages = _pages(source, content)
    if not pages or not any(page.strip() for page in pages):
        raise ValueError("no readable text")
    if review_report_pages(pages).flagged:
        return "quarantined"
    if source["kind"] == "html" and hasattr(db, "source_lines") and not _new_lines(pages, db.source_lines(source["url"])):
        return "known"
    pages[0] = f"來源：{source['url']}\n擷取日：{today.isoformat()}\n\n{pages[0]}"
    digest = hashlib.sha256(f"trusted:{source['key']}:{hashlib.sha256(_hash_input(source, content)).hexdigest()}".encode()).hexdigest()
    _, duplicate = db.save_extracted(
        title=source["title"], publisher=source["publisher"], published_at=today, visibility="public",
        uploaded_by=TRUSTED_UPLOADER, digest=digest, pdf=b"", pages=pages, source_url=source["url"], status="claims_pending")
    return "known" if duplicate else "new"


def _new_lines(pages: list[str], known: set[str]) -> list[str]:
    """Sentences no stored version has shown. Menus that come and go and an "Updated <date>" stamp are not news:
    the NIST project page was stored seven times in two weeks because of them."""
    plain = lambda line: STAMP.sub("", line).strip()
    seen = {plain(line) for line in known}
    return [line for page in pages for line in page.splitlines() if len(plain(line)) >= NEWS_LINE and plain(line) not in seen]


def _hash_input(source: dict, content) -> bytes:
    """What decides 'unchanged': the document bytes, or for a web page its readable text (menus and scripts change daily)."""
    return content if isinstance(content, bytes) else html_text(content).encode()


def collect(db, sources=None, fetch=fetch_source, now: datetime | None = None) -> dict:
    """One pass over the registry. A source that is down, unreadable or flagged never stops the others."""
    today = (now or datetime.now(timezone.utc)).date()
    counts = {"new": 0, "known": 0, "failed": 0, "quarantined": 0}
    for source in SOURCES if sources is None else sources:
        try:
            counts[record(db, source, fetch(source), today)] += 1
        except Exception as exc:
            logger.warning("Trusted source %s failed: %s", source["key"], type(exc).__name__)
            counts["failed"] += 1
    if hasattr(db, "archive_superseded"):
        db.archive_superseded(TRUSTED_UPLOADER)
    return counts

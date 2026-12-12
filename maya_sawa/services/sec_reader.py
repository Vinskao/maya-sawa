"""SEC EDGAR read-through for the scheduled AI analysis (docs/SEC_READER.md).

The cloud environment the routines run in blocks sec.gov, so maya-sawa (which can reach it) lists a company's recent
filings and returns a filing document as plain text. Only data.sec.gov submissions and www.sec.gov/Archives/edgar/data
pages are fetched, with SEC's required User-Agent, cached so repeated runs do not hit SEC again.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

import httpx

from .sec_filings import USER_AGENT, filing_text

FORMS = {"8-K", "8-K/A", "10-Q", "10-K", "10-Q/A", "10-K/A", "4", "6-K", "20-F", "DEF 14A", "S-1"}
MAX_TEXT = 200_000
MAX_BYTES = 15 * 1024 * 1024
TTL = 6 * 3600
_cache: dict[str, tuple[float, object]] = {}


def _cached(key, load):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    value = load()
    if len(_cache) > 300:
        _cache.clear()
    _cache[key] = (time.monotonic(), value)
    return value


def allowed_document_url(url: str) -> bool:
    parts = urlsplit(url)
    return (parts.scheme == "https" and (parts.hostname or "").lower() == "www.sec.gov" and not parts.query
            and re.fullmatch(r"/Archives/edgar/data/\d+/[0-9A-Za-z/_.-]+\.(htm|html|xml|txt)|/Archives/edgar/data/\d+/\d+/index\.json", parts.path) is not None
            and ".." not in parts.path)


def filings_from_submissions(raw: dict, forms: set[str], limit: int) -> list[dict]:
    recent = (raw.get("filings") or {}).get("recent") or {}
    cik = str(int(raw.get("cik") or 0))
    out = []
    for i, form in enumerate(recent.get("form") or []):
        if form not in forms:
            continue
        accn = recent["accessionNumber"][i]
        folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}"
        doc = recent["primaryDocument"][i]
        out.append({"form": form, "filed": recent["filingDate"][i], "reportDate": (recent.get("reportDate") or [""] * (i + 1))[i],
                    "accession": accn, "items": (recent.get("items") or [""] * (i + 1))[i],
                    "description": (recent.get("primaryDocDescription") or [""] * (i + 1))[i],
                    "url": f"{folder}/{doc}", "files": f"{folder}/index.json"})
        if len(out) >= limit:
            break
    return out


def _get(url: str) -> httpx.Response:
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=False) as client:
        response = client.get(url)
        response.raise_for_status()
        if len(response.content) > MAX_BYTES:
            raise ValueError("SEC document is too large")
        return response


def recent_filings(code: str, forms: set[str] | None = None, limit: int = 20) -> dict:
    import asyncio
    from .overseas_financials import _sec_cik

    async def cik():
        async with httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT}) as client:
            return await _sec_cik(code.upper(), client)

    found = asyncio.run(cik())
    if not found:
        return {"code": code.upper(), "cik": None, "filings": []}
    raw = _cached(f"sub:{found}", lambda: _get(f"https://data.sec.gov/submissions/CIK{found}.json").json())
    return {"code": code.upper(), "cik": found, "company": raw.get("name"),
            "filings": filings_from_submissions(raw, forms or FORMS, max(1, min(limit, 50)))}


def document(url: str) -> dict:
    if not allowed_document_url(url):
        raise ValueError("Only www.sec.gov/Archives/edgar/data documents are allowed")

    def load():
        if url.endswith("/index.json"):        # a filing's file list: find the Exhibit 99.1 press release etc.
            folder = url.rsplit("/", 1)[0]
            items = (_get(url).json().get("directory") or {}).get("item") or []
            return {"url": url, "files": [{"name": i.get("name"), "size": i.get("size"), "url": f"{folder}/{i.get('name')}"}
                                          for i in items if i.get("name")]}
        body = _get(url).text
        text = filing_text(body)
        return {"url": url, "chars": len(text), "truncated": len(text) > MAX_TEXT, "text": text[:MAX_TEXT]}
    return _cached(f"doc:{url}", load)

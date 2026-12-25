"""Comparison of the companies in one industry group (docs/PEER_COMPARISON.md).

The table is fixed: figure rows are filled from stored prices and filings, so a new group has a useful table at once, and
the text rows are written by the scheduled routine (routines/peer-comparison.md) as productType=peer, code = group id.
"""
import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta, timezone

RECORD_CODE = re.compile(r"^[A-Z0-9]{1,12}(-[A-Z]{2})?$")
MAX_COMPANIES = 10
MAX_CONTENT = 60000
REFRESH_DAYS = 7
TEXT_ROWS = {
    "positioning": {"zh": "產品與定位", "en": "Products and role"},
    "technology": {"zh": "技術做法", "en": "Technology"},
    "moat": {"zh": "不可替代性", "en": "How hard to replace"},
    "customers": {"zh": "客戶與認證", "en": "Customers and certification"},
    "business": {"zh": "怎麼賺錢", "en": "How it earns"},
    "risk": {"zh": "主要風險", "en": "Main risk"},
}
FIGURE_ROWS = {
    "change1m": {"zh": "近 1 個月股價", "en": "Price, 1 month"},
    "change6m": {"zh": "近半年股價", "en": "Price, 6 months"},
    "fromHigh": {"zh": "離一年高點", "en": "From 1-year high"},
    "revenueYoY": {"zh": "營收年增率", "en": "Revenue growth (YoY)"},
    "grossMargin": {"zh": "毛利率", "en": "Gross margin"},
    "operatingMargin": {"zh": "營業利益率", "en": "Operating margin"},
}
BASIS = {"fact", "inference", "unknown"}   # stated by a source, concluded by the writer, or not found


# The instructions ask for these points; as a title they say nothing about the companies.
EMPTY_TITLES = ("領先者的弱點", "落後者的優勢", "看起來像但其實不同")
# How the search went is no fact about a company.
OWN_WORDS = re.compile(r"本次(?=搜尋|查|資料)|本輪|這輪|站內|本站|查不到|未查到|未找到|沒有?查到|資料不足")
SUMMARY_MIN = 60   # the summary is also the text of a social post (services/social/comparison_promo.py)


def _text(value, where: str, limit: int) -> list[str]:
    """Problems of one bilingual text, each with where it is."""
    if not isinstance(value, dict):
        return [f"{where} needs zh and en"]
    problems = []
    for lang, most in (("zh", limit), ("en", limit * 3)):
        text = value.get(lang)
        if not isinstance(text, str) or not text.strip():
            problems.append(f"{where}.{lang} is empty")
        elif len(text) > most:
            problems.append(f"{where}.{lang} is longer than {most} characters")
        elif lang == "zh" and (own := OWN_WORDS.search(text)):
            problems.append(f"{where}.zh 寫了查資料的過程（{own.group(0)}）：讀者只需要事實；查不到就寫「公開資料沒有說明…」並用 unknown")
    return problems


def validate_comparison(content: str, members: list[dict], today: date | None = None) -> dict:
    """Checks one comparison against its group. Raises ValueError: the first problem of the structure, or every problem of the
    texts at once (one per line), so the routine can fix them in one go."""
    if len(content) > MAX_CONTENT:
        raise ValueError(f"Comparison must be at most {MAX_CONTENT} characters")
    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Comparison must be JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ValueError("Comparison must be a JSON object")
    try:
        as_of = date.fromisoformat(str(data.get("asOf")))
    except ValueError as exc:
        raise ValueError("asOf must be YYYY-MM-DD") from exc
    if as_of > (today or datetime.now(timezone.utc).date()) + timedelta(days=1):
        raise ValueError("asOf is in the future")
    companies = data.get("companies")
    if not isinstance(companies, list) or not 2 <= len(companies) <= MAX_COMPANIES:
        raise ValueError(f"companies must list 2 to {MAX_COMPANIES} companies")
    codes = []
    for company in companies:
        code = str(company.get("recordCode", "")) if isinstance(company, dict) else ""
        if not RECORD_CODE.match(code) or not str(company.get("name", "")).strip():
            raise ValueError(f"Invalid company {code!r}: needs recordCode (2330, NVDA-US) and name")
        codes.append(code)
    if len(set(codes)) != len(codes):
        raise ValueError("companies has a duplicate recordCode")
    missing = [m["recordCode"] for m in members if m["recordCode"] not in codes]
    if missing and len(members) <= MAX_COMPANIES:
        raise ValueError(f"companies is missing group members {', '.join(missing)}")
    rows = data.get("rows")
    if not isinstance(rows, dict) or set(rows) != set(TEXT_ROWS):
        raise ValueError(f"rows must be exactly {', '.join(TEXT_ROWS)}")
    differences = data.get("differences")
    if not isinstance(differences, list) or not 2 <= len(differences) <= 5:
        raise ValueError("differences must have 2 to 5 items")
    for key, cells in rows.items():
        if not isinstance(cells, dict) or set(cells) != set(codes):
            raise ValueError(f"rows.{key} needs one cell for every company")
    problems = _text(data.get("summary"), "summary", 200)
    if not problems and len(data["summary"]["zh"].strip()) < SUMMARY_MIN:
        problems.append(f"summary.zh 只有 {len(data['summary']['zh'].strip())} 字，至少 {SUMMARY_MIN} 字：先講差在哪，再講這個差別對獲利的意思")
    for key, cells in rows.items():
        for code, cell in cells.items():
            problems += _text(cell, f"rows.{key}.{code}", 90)
            if isinstance(cell, dict) and cell.get("basis") not in BASIS:
                problems.append(f"rows.{key}.{code}.basis must be fact, inference or unknown")
    for i, item in enumerate(differences):
        item = item if isinstance(item, dict) else {}
        found = _text(item.get("title"), f"differences[{i}].title", 40)
        if not found and (empty := next((words for words in EMPTY_TITLES if words in item["title"]["zh"]), None)):
            found.append(f"differences[{i}].title.zh 是指示裡的話（{empty}），不是結論：寫出是哪一家、差在哪")
        problems += found + _text(item.get("body"), f"differences[{i}].body", 320)
    sources = data.get("sources")
    if not isinstance(sources, list) or not 2 <= len(sources) <= 30:
        raise ValueError("sources must have 2 to 30 items")
    for i, source in enumerate(sources):
        if not isinstance(source, dict) or not str(source.get("title", "")).strip() or not re.match(r"^https://[^\s\"'<>]+$", str(source.get("url", ""))):
            raise ValueError(f"sources[{i}] needs a title and an https url")
    if problems:
        raise ValueError("\n".join(problems))
    return data


def price_figures(bars: list[dict]) -> dict:
    closes = [row["close"] for row in bars if row.get("close")][-250:]   # one year of sessions
    if not closes:
        return {}
    last = closes[-1]
    change = lambda sessions: round((last / closes[-1 - sessions] - 1) * 100, 1) if len(closes) > sessions else None
    return {"change1m": change(20), "change6m": change(120), "fromHigh": round((last / max(closes) - 1) * 100, 1), "priceDate": bars[-1]["date"]}


def taiwan_figures(metrics: dict) -> dict:
    month = next((row for row in reversed(metrics.get("monthly") or []) if row.get("yoyPercent") is not None), None)
    quarter = next((row for row in reversed(metrics.get("quarterly") or []) if row.get("grossMargin") is not None or row.get("operatingMargin") is not None), None)
    found = {}
    if month:
        found.update(revenueYoY=round(month["yoyPercent"], 1), revenuePeriod=month["period"])
    if quarter:
        found.update(grossMargin=quarter.get("grossMargin"), operatingMargin=quarter.get("operatingMargin"), marginPeriod=quarter["period"])
    return found


def overseas_figures(quarterly: list[dict]) -> dict:
    """Growth compares the same quarter a year apart (the end date may move a few days in a 52-week fiscal year)."""
    rows = [row for row in quarterly or [] if row.get("revenue") and row.get("end")]
    if not rows:
        return {}
    now = max(rows, key=lambda row: row["end"])
    end = date.fromisoformat(now["end"])
    before = next((row for row in rows if 350 <= (end - date.fromisoformat(row["end"])).days <= 380), None)
    percent = lambda value: round(value / now["revenue"] * 100, 1) if value is not None else None
    return {"revenueYoY": round((now["revenue"] / before["revenue"] - 1) * 100, 1) if before else None,
            "grossMargin": percent(now.get("grossProfit")), "operatingMargin": percent(now.get("operatingIncome")),
            "revenuePeriod": now["end"], "marginPeriod": now["end"]}


def instrument_key(record_code: str) -> tuple[str, str]:
    code, _, market = record_code.partition("-")
    return market or "TW", code


def _moment(stamp: str) -> datetime:
    at = datetime.fromisoformat(stamp)
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def is_due(group: dict, analysis: dict | None, now: datetime) -> bool:
    """Never written, a week old, or the group's members changed since."""
    if not analysis:
        return True
    written = _moment(analysis["updatedAt"])
    return now - written >= timedelta(days=REFRESH_DAYS) or _moment(group["updatedAt"]) > written


def read_analysis(row: dict | None) -> dict | None:
    if not row:
        return None
    try:
        content = json.loads(row["content"])
    except (TypeError, ValueError):
        return None
    return {"revision": row["revision"], "model": row["model"], "updatedAt": row["updatedAt"], **content,
            "researcher": row.get("researcher")}


class PeerComparison:
    CACHE_SECONDS = 600

    def __init__(self, industries, analyses, prices, taiwan, overseas, clock=time.monotonic, english=dict, overseas_english=lambda codes: {}):
        """taiwan(code) -> metrics; overseas(code, market) -> quarterly rows; both read stored data. english() -> official names by code;
        overseas_english(record codes) -> names of foreign companies."""
        self.overseas_english = overseas_english
        self.english = english
        self.industries, self.analyses, self.prices, self.taiwan, self.overseas = industries, analyses, prices, taiwan, overseas
        self._cache: dict[str, tuple[float, dict]] = {}
        self.clock = clock

    def _written(self) -> dict[str, dict]:
        return {row["code"].lower(): row for row in self.analyses.list("peer")}

    def overview(self, now: datetime | None = None) -> list[dict]:
        """Every group with the state of its comparison; the ones the routine should write next come first."""
        now, written = now or datetime.now(timezone.utc), self._written()
        groups = []
        for group in self.industries.list_groups():
            row = written.get(group["id"])
            groups.append({"id": group["id"], "name": group["name"], "members": group["members"], "due": is_due(group, row, now),
                           "updatedAt": row["updatedAt"] if row else None, "revision": row["revision"] if row else 0})
        return sorted(groups, key=lambda g: (not g["due"], g["updatedAt"] or ""))

    async def figures(self, record_code: str) -> dict:
        cached = self._cache.get(record_code)
        if cached and self.clock() - cached[0] < self.CACHE_SECONDS:
            return cached[1]
        market, code = instrument_key(record_code)
        stored = (await asyncio.to_thread(self.prices, [(market, code)])).get((market, code))
        found = price_figures(stored["bars"]) if stored else {}
        try:
            found.update(taiwan_figures(await self.taiwan(code)) if market == "TW" else overseas_figures(await self.overseas(code, market)))
        except Exception:   # one source down leaves its cells empty; the table still shows
            return found
        self._cache[record_code] = (self.clock(), found)
        return found

    async def _english(self) -> dict[str, str]:
        """The daily download may be slow: the table does not wait for it, the next request has the names."""
        try:
            return await asyncio.wait_for(asyncio.shield(asyncio.to_thread(self.english)), 5)
        except Exception:
            return {}

    async def group(self, group_id: str) -> dict | None:
        group = await asyncio.to_thread(self.industries.group, group_id)
        if not group:
            return None
        saved = await asyncio.to_thread(self.analyses.read, "peer", group_id.upper())
        analysis = read_analysis(saved["analysis"])
        roles = {m["recordCode"]: m["role"] for m in group["members"]}
        listed = [{"recordCode": m["recordCode"], "name": m["name"]} for m in group["members"]]
        if analysis:   # the writer may add peers outside the group, e.g. Meta's rivals; members added later still show
            named = [{"recordCode": c["recordCode"], "name": c["name"]} for c in analysis["companies"]]
            listed = named + [m for m in listed if m["recordCode"] not in {c["recordCode"] for c in named}]
        english = await self._english()
        chinese_only = [c["recordCode"] for c in listed if "-" in c["recordCode"] and re.search(r"[\u3400-\u9fff]", c["name"])]
        if chinese_only:
            try:
                english = {**english, **await asyncio.wait_for(asyncio.to_thread(self.overseas_english, chinese_only), 8)}
            except Exception:   # the table is worth more than the name
                pass
        listed = [{**c, **({"nameEn": english[c["recordCode"]]} if c["recordCode"] in english else {})} for c in listed]
        figures = await asyncio.gather(*(self.figures(c["recordCode"]) for c in listed))
        return {"id": group["id"], "name": group["name"],
                "companies": [{**c, "member": c["recordCode"] in roles, "role": roles.get(c["recordCode"], ""), "figures": f} for c, f in zip(listed, figures)],
                "figureRows": [{"key": key, "label": label} for key, label in FIGURE_ROWS.items()],
                "textRows": [{"key": key, "label": label} for key, label in TEXT_ROWS.items()],
                "analysis": analysis, "revision": saved["analysis"]["revision"] if saved["analysis"] else 0}


def comparison_instruments() -> set[tuple[str, str]]:
    """Every company in a group or a written comparison, so their prices are collected even when nobody holds them."""
    from ..databases.market_ai_analysis_db import market_ai_analysis_db
    from ..databases.market_industry_db import market_industry_db
    codes = {m["recordCode"] for group in market_industry_db.list_groups() for m in group["members"]}
    for row in market_ai_analysis_db.list("peer"):
        codes.update(c["recordCode"] for c in (read_analysis(row) or {}).get("companies", []))
    return {instrument_key(code) for code in codes}


async def _taiwan(code: str) -> dict:
    from .market_fundamentals import market_fundamentals_service
    return (await market_fundamentals_service.get(code))["metrics"]


async def _overseas(code: str, market: str) -> list[dict]:
    from .ibkr_research import ibkr_research_collector
    saved = await asyncio.to_thread(ibkr_research_collector.read, code, market)
    return ((saved.get("datasets") or {}).get("financials") or {}).get("payload", {}).get("quarterly", [])


def _default() -> PeerComparison:
    from ..databases.market_ai_analysis_db import market_ai_analysis_db
    from ..databases.market_industry_db import market_industry_db
    from .english_names import english_names, overseas_names
    from .price_fallback import get_price_fallback
    return PeerComparison(market_industry_db, market_ai_analysis_db, lambda items: get_price_fallback().read(items), _taiwan, _overseas, english=english_names, overseas_english=overseas_names)


peer_comparison = _default()

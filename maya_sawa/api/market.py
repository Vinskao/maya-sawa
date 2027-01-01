import asyncio
from pathlib import Path
import hashlib
import hmac
import os
import time
import logging
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pydantic import BaseModel, Field, field_validator, model_validator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response

from ..core.public_api import public_data
from ..core import public_schemas
from ..core.auth.keycloak import require_authenticated, require_manage_users_request, require_palais_reader
from ..core.auth.internal import require_internal_secret

from ..services.shioaji_market import (
    ShioajiCacheUnavailableError,
    ShioajiNotConfiguredError,
    shioaji_market_service,
)
from ..services.ibkr_market import (
    IbkrCacheUnavailableError,
    IbkrNotConfiguredError,
    IbkrUnavailableError,
    attach_taiwan_only_regions,
    ibkr_market_service,
    merge_ibkr_into_portfolio,
)
from ..services.binance_account import binance_account_service, merge_binance_into_portfolio
from ..databases.portfolio_history_db import portfolio_history_db
from ..databases.market_dashboard_db import market_dashboard_db, market_for_currency
from ..databases.market_history_db import market_history_db
from ..databases.market_ai_analysis_db import market_ai_analysis_db, AnalysisConflict
from ..databases.analysis_timestamp_db import analysis_timestamp_db
from ..databases.market_price_target_db import market_price_target_db
from ..databases.market_notification_db import market_notification_db
from ..databases.market_watch_db import market_watch_db
from ..databases.market_weekly_proposals_db import market_weekly_proposals_db, InboxFull
from ..databases.market_reports_db import market_reports_db
from ..services import market_price_targets
from ..services.market_research import validate_research_content, list_research
from ..databases.market_industry_db import market_industry_db, validate_group
from ..databases.sector_link_db import sector_link_db, validate_sector
from ..services.market_selection import attach_underlying
from ..services.market_history_collector import market_history_collector
from ..services.market_fundamentals import market_fundamentals_service
from ..services.market_company_events import market_company_events_service
from ..services.holdings_visibility import (instrument, largest, sees_all_holdings, visitor_brief, visitor_dashboard, visitor_events,
                                            visitor_message)
from ..services.market_brief import brief_markdown, market_brief_service
from ..services.relative_strength import closes_from_history, event_tracking, relative_streak
from ..databases.market_signal_events_db import market_signal_events_db
from ..services import market_macro as market_macro_module
from ..services.market_macro import market_macro_service, MACRO_ENABLED
from ..services import market_automation, market_watch, portfolio_beta, schedule_log, telegram_notify
from ..services.routine_cost import estimate_cost
from ..services.token_reporter import report_token_usage_async

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/market", tags=["market"])


@router.get("/dashboard/overseas/{code}", **public_data("海外標的（IBKR 美、日、韓）與 Binance 加密貨幣日線、報價與資料狀態", "行情與標的", schema=public_schemas.OVERSEAS, examples=public_schemas.OVERSEAS_EXAMPLES))
async def get_overseas_research(code: str, market: str):
    """Public contract/market data from PostgreSQL only; no broker or account access."""
    from ..services.ibkr_research import ibkr_research_collector
    code, market = code.strip().upper(), market.strip().upper()
    if not re.fullmatch(r'[A-Z0-9.-]{1,24}', code) or market not in {'US', 'JP', 'KR', 'HK', 'CRYPTO'}:
        raise HTTPException(status_code=422, detail='Invalid overseas instrument identity')
    if market == 'CRYPTO':
        from ..services import binance_market
        if code not in await asyncio.to_thread(binance_market.tracked_symbols):
            raise HTTPException(status_code=404, detail='Crypto symbol is not collected')
        try:
            return await asyncio.to_thread(binance_market.binance_market_collector.read, code)
        except Exception:
            logger.exception('Persisted Binance data unavailable')
            raise HTTPException(status_code=503, detail='Persisted crypto data temporarily unavailable')
    try:
        return await asyncio.to_thread(ibkr_research_collector.read, code, market)
    except Exception:
        logger.exception('Persisted IBKR research unavailable')
        raise HTTPException(status_code=503, detail='Persisted overseas data temporarily unavailable')


@router.get("/dashboard/bars", **public_data("多檔股票近一年日線（一次最多 120 檔）", "行情與標的"))
async def get_stored_bars(codes: str, days: int = 90):
    """Daily bars of several stocks in one read, e.g. codes=2330-TW,NVDA-US. Stored rows only; unknown codes are left out."""
    from ..services.price_fallback import get_price_fallback, report_instruments
    items = report_instruments(codes.split(",")[:120])
    if not items or not 1 <= days <= 260:
        raise HTTPException(status_code=422, detail="codes must look like 2330-TW,NVDA-US and days must be 1-260")
    stored = await asyncio.to_thread(get_price_fallback().read, sorted(items))
    return {"items": {f"{code}-{market}": {"source": row["source"], "fetchedAt": row["fetchedAt"], "bars": row["bars"][-days:]}
                      for (market, code), row in stored.items()}}


class DashboardCustomSelection(BaseModel):
    symbols: list[dict[str, str]] = Field(max_length=5)


class MarketAiAnalysisUpdate(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=60000)   # 20000 except productType=peer, checked in the endpoint
    expectedRevision: int = Field(ge=0)

    @field_validator("model", "content")
    @classmethod
    def nonblank(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Must not be blank")
        return value


def analysis_target(code: str, product_type: str):
    normalized = code.strip().upper()
    if product_type not in {"stock", "futures", "crypto", "macro", "macro-node", "research", "outlook", "peer"} \
            or not re.fullmatch(r"[A-Z0-9-]{1,48}" if product_type == "peer" else r"[A-Z0-9-]{1,24}", normalized):
        raise HTTPException(status_code=422, detail="Invalid instrument code or productType")
    # One shared macro commentary that every instrument analysis reads instead of restating.
    if product_type == "macro" and normalized != "US":
        raise HTTPException(status_code=422, detail="Macro commentary code must be US")
    # "outlook": one annual AI long-term outlook set from the benchmark line-up; daily readings and holdings cite it.
    if product_type == "outlook" and normalized != "AI":
        raise HTTPException(status_code=422, detail="Outlook code must be AI")
    # "macro-node": one analysis per node of the macro logic chains; the code is the node id from the frontend graph.
    return product_type, normalized


@router.get("/dashboard/analysis/{code}", **public_data("AI 分析、研究圖與其歷史版本", "AI 分析與研究", schema=public_schemas.ANALYSIS, examples=public_schemas.ANALYSIS_EXAMPLES))
async def get_market_ai_analysis(code: str, productType: str = "stock"):
    target = analysis_target(code, productType)
    try:
        result = await asyncio.to_thread(market_ai_analysis_db.read, *target)
    except Exception as exc:
        logger.exception("AI analysis read failed")
        raise HTTPException(status_code=503, detail="Analysis database unavailable") from exc
    return {"code": target[1], "productType": target[0], **result,
            "historyLimit": 20, "writeMethod": "PUT",
            "writeAccess": "owner SSO or configured X-Market-Agent-Key",
            "instructions": "Read the current analysis, review this instrument's data, then update the same analysis. "
                "Send model, content and expectedRevision (current revision, or 0 if absent). "
                "On 409 reload and reconcile your draft. Verify the returned saved revision."}


STAMP_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


@router.get("/timestamps", **public_data("AI 分析每日時間戳記（OpenTimestamps／比特幣）", "AI 分析與研究"))
async def list_analysis_timestamps():
    """One proof per Taipei day; the manifest lists that day's analysis revisions by SHA-256. See docs/ANALYSIS_TIMESTAMPS.md."""
    try:
        records = await asyncio.to_thread(analysis_timestamp_db.recent)
    except Exception as exc:
        logger.exception("Analysis timestamps read failed")
        raise HTTPException(status_code=503, detail="Timestamp database unavailable") from exc
    return {"days": [{"day": r["day"], "digest": r["digest"], "revisionCount": r["revisionCount"], "status": r["status"],
                      "bitcoinHeight": r["bitcoinHeight"], "calendars": r["calendars"], "submittedAt": r["submittedAt"].isoformat(),
                      "manifestUrl": f"/maya-sawa/market/timestamps/{r['day']}/manifest",
                      "proofUrl": f"/maya-sawa/market/timestamps/{r['day']}/proof"} for r in records],
            "verify": "Download the manifest and its .ots proof, then drop both on https://opentimestamps.org to verify."}


async def _stamp_record(day: str) -> dict:
    if not STAMP_DAY.fullmatch(day):
        raise HTTPException(status_code=404, detail="No timestamp for that day")
    try:
        record = await asyncio.to_thread(analysis_timestamp_db.get, day)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Timestamp database unavailable") from exc
    if not record:
        raise HTTPException(status_code=404, detail="No timestamp for that day")
    return record


@router.get("/timestamps/{day}/manifest", **public_data("某日被蓋章的分析清單（原始檔）", "AI 分析與研究"))
async def get_analysis_timestamp_manifest(day: str):
    record = await _stamp_record(day)
    return Response(record["manifest"].encode(), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="ai-analysis-{day}.json"'})


@router.get("/timestamps/{day}/proof", **public_data("某日的 OpenTimestamps 證明檔（.ots）", "AI 分析與研究"))
async def get_analysis_timestamp_proof(day: str):
    record = await _stamp_record(day)
    return Response(record["proof"], media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="ai-analysis-{day}.json.ots"'})


AGENT_EDITOR = "agent:scheduled-analysis"
AGENT_PRODUCT_TYPES = {"stock", "futures", "macro", "macro-node", "research", "outlook", "peer"}


async def analysis_editor(request: Request) -> str:
    """Who is writing an AI analysis: the signed-in owner, or the scheduled analysis routine. Any other signed-in account
    (every registered member) is refused: the analysis is published on the site under the editor's name.

    The routine has no Keycloak login. It sends X-Market-Agent-Key, and the server keeps only that key's SHA-256
    (MARKET_AGENT_KEY_SHA256), so the deployment config holds no usable secret. The key writes only this endpoint.
    """
    key = request.headers.get("x-market-agent-key")
    if key is None:
        claims = await require_manage_users_request(request)
        if not claims.get("sub"):
            raise HTTPException(status_code=401, detail="Authenticated identity required")
        return str(claims["sub"])
    expected = os.environ.get("MARKET_AGENT_KEY_SHA256", "").strip().lower()
    if not expected or not hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), expected):
        raise HTTPException(status_code=401, detail="Invalid agent key")
    return AGENT_EDITOR


@router.put("/dashboard/analysis/{code}")
async def put_market_ai_analysis(code: str, body: MarketAiAnalysisUpdate, productType: str = "stock",
                                 editor: str = Depends(analysis_editor)):
    target = analysis_target(code, productType)
    if editor == AGENT_EDITOR and target[0] not in AGENT_PRODUCT_TYPES:
        raise HTTPException(status_code=403, detail="The agent key cannot write this analysis type")
    if target[0] != "peer" and len(body.content) > 20000:
        raise HTTPException(status_code=422, detail="content must be at most 20000 characters")
    if target[0] == "peer":
        from ..services.peer_comparison import validate_comparison
        group = await asyncio.to_thread(market_industry_db.group, target[1].lower())
        if not group:
            raise HTTPException(status_code=404, detail="Unknown industry group")
        try:
            validate_comparison(body.content, group["members"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if target[0] == "research":
        try:
            validate_research_content(body.content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if target[0] == "outlook":
        from ..services.benchmark_outlook import validate_outlook_content
        try:
            validate_outlook_content(body.content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        analysis = await asyncio.to_thread(market_ai_analysis_db.save, *target, body.model, body.content,
                                          body.expectedRevision, str(editor))
        return {"analysis": analysis, "saved": True}
    except AnalysisConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("AI analysis save failed")
        raise HTTPException(status_code=503, detail="Analysis database unavailable") from exc


class NotifyBody(BaseModel):
    kind: str = Field(pattern="^(update|attention)$")
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=3000)


class StockChipSearchBody(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=2)
    asOf: date
    evidence: dict[str, str] | None = Field(default=None, max_length=2)

    @field_validator("codes")
    @classmethod
    def validate_chip_search_codes(cls, codes: list[str]) -> list[str]:
        if any(not re.fullmatch(r"[0-9]{4}", code) for code in codes):
            raise ValueError("Expected eligible Taiwan stock codes")
        return list(dict.fromkeys(codes))

    @model_validator(mode="after")
    def validate_mode(self):
        if self.evidence is None:
            if "3037" in self.codes:
                raise ValueError("Instrument excluded from Telegram source searches")
        elif self.evidence.keys() != set(self.codes) or any(
            not facts.strip() or len(facts) > 3000 for facts in self.evidence.values()
        ):
            raise ValueError("Provide 1–3000 evidence characters for every requested code")
        return self


_REVIEW_USAGE: dict[str, int] = {}


def _take_review_slot() -> bool:
    """Daily cap (Taipei day) on review calls, so one busy shift cannot use up the Gemini key shared with the news digest,
    Telegram source search and AI visibility checks. Counted per pod; a restart starts the day again."""
    limit = int(os.getenv("STOCK_REVIEW_DAILY_LIMIT", "10") or 10)
    today = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
    for day in [d for d in _REVIEW_USAGE if d != today]:
        del _REVIEW_USAGE[day]
    if _REVIEW_USAGE.get(today, 0) >= limit:
        return False
    _REVIEW_USAGE[today] = _REVIEW_USAGE.get(today, 0) + 1
    return True


@router.post("/stock-chip-search")
async def stock_chip_search(body: StockChipSearchBody, request: Request):
    """Find source leads or review supplied evidence without publishing anything."""
    _verify_agent_key(request)
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if body.evidence is not None:
        from ..services import news_digest

        if key and not _take_review_slot():
            logger.warning("Stock review daily limit reached")
            return {"status": "limited", "analysis": None}
        analysis = await asyncio.to_thread(news_digest.analyze_stock_chips, body.evidence, body.asOf, key) if key else None
        return {"status": "ok" if analysis else "unavailable", "analysis": analysis}
    if not key:
        return {"status": "unavailable", "leads": None}

    from ..services.news_digest import find_stock_chip_sources

    leads = await asyncio.to_thread(find_stock_chip_sources, body.codes, body.asOf, key)
    return {"status": "ok" if leads else "unavailable", "leads": leads}


@router.post("/notify")
async def notify_owner(body: NotifyBody, request: Request):
    """A scheduled routine tells the owner something over Telegram: 'update' (work saved) or 'attention' (it needs a
    login or is stuck). Agent key only; the bot token and chat id stay in the deployment environment."""
    _verify_agent_key(request)
    await schedule_log.told(body.title)
    try:  # routines often write bare codes; add the instrument names the owner reads by
        names = await asyncio.to_thread(instrument_names)
        body = body.model_copy(update={"title": telegram_notify.name_codes(body.title, names),
                                       "body": telegram_notify.name_codes(body.body, names)})
    except Exception:
        logger.exception("Instrument names unavailable; sending the notification as written")
    if telegram_notify.category(body.kind, body.title) != "log":  # a work report is kept by `send`, for the evening digest
        try:  # keep a copy for the site's bell; a storage failure must not stop the Telegram message
            await asyncio.to_thread(market_notification_db.add, body.kind, telegram_notify.mask(body.title),
                                    telegram_notify.mask(body.body))
        except Exception:
            logger.exception("Notification history save failed")
    return await asyncio.to_thread(telegram_notify.send, body.kind, body.title, body.body)


def instrument_names() -> dict[str, str]:
    """Code -> name for the instruments the routines analyze (holdings, custom, AI watch). A code shared by two
    different names (e.g. Tokyo 6857 vs Taiwan 6857) is left out rather than guessed."""
    rows = market_dashboard_db.latest_auto()["positions"] + market_dashboard_db.custom_symbols() + market_dashboard_db.watch_symbols()
    names: dict[str, str] = {}
    ambiguous: set[str] = set()
    for row in rows:
        code, name = str(row.get("code") or "").upper(), str(row.get("name") or "").strip()
        if not code or not name or name.upper() == code:
            continue
        if names.get(code, name) != name:
            ambiguous.add(code)
        names[code] = name
    return {code: name for code, name in names.items() if code not in ambiguous}


async def optional_owner(request: Request) -> dict | None:
    """The owner's claims, or None for anyone else (signed out, bad token or another account)."""
    try:
        return await require_manage_users_request(request)
    except HTTPException:
        return None


VISIT = timedelta(hours=24)  # the longest a visit can last; the site starts a new one after the same time (notifications/since.ts)


@router.get("/notifications")
async def list_notifications(limit: int = 100, since: datetime | None = None, owner: dict | None = Depends(optional_owner),
                             everything: bool = Depends(sees_all_holdings)):
    """Routine notification history (newest first), shown in the site's bell. The owner sees everything. Everybody else sees
    only what was published during this visit (`since`, never further back than VISIT; without it nothing), and never a work
    report or something the owner has to do; without signing in also not which shares are held. Decided here: the address
    can be read without the site."""
    limit = max(1, min(limit, 200))
    try:
        if owner:
            return {"notifications": await asyncio.to_thread(market_notification_db.recent, limit)}
        if since is None:
            return {"notifications": []}
        since = since.replace(tzinfo=timezone.utc) if since.tzinfo is None else since
        rows = await asyncio.to_thread(market_notification_db.recent, limit, ("update",), max(since, datetime.now(timezone.utc) - VISIT))
        rows = [row for row in rows if telegram_notify.category(row["kind"], row["title"]) == "read"]
        return {"notifications": rows if everything else [shown for row in rows if (shown := visitor_message(row))]}
    except Exception as exc:
        logger.exception("Notification history read failed")
        raise HTTPException(status_code=503, detail="Notification database unavailable") from exc


class ReceiptBody(BaseModel):
    ids: list[str] = Field(max_length=200)

    @field_validator('ids')
    @classmethod
    def validate_ids(cls, ids):
        if any(len(value) > 200 or not re.fullmatch(r'(?:routine:\d+|diary:[A-Za-z0-9:.+_-]+)', value) for value in ids):
            raise ValueError('Invalid notification ID')
        return ids


def receipt_identity(claims: dict) -> str:
    """The verified token's `sub`. The issuer was already checked by require_authenticated; it is not part of the key."""
    subject = claims.get('sub')
    if not isinstance(subject, str) or not subject:
        raise HTTPException(status_code=401, detail='Token identity missing')
    return subject


@router.get('/notification-receipts')
async def get_notification_receipts(claims: dict = Depends(require_authenticated)):
    subject = receipt_identity(claims)
    try:
        return {'ids': await asyncio.to_thread(market_notification_db.read_ids, subject)}
    except Exception as exc:
        logger.exception('Notification receipts read failed')
        raise HTTPException(status_code=503, detail='Notification receipts unavailable') from exc


@router.post('/notification-receipts')
async def save_notification_receipts(body: ReceiptBody, claims: dict = Depends(require_authenticated)):
    subject = receipt_identity(claims)
    try:
        await asyncio.to_thread(market_notification_db.mark_read, subject, body.ids)
        return {'saved': True}
    except Exception as exc:
        logger.exception('Notification receipts save failed')
        raise HTTPException(status_code=503, detail='Notification receipts unavailable') from exc


class RoutineModelUsage(BaseModel):
    model: str = Field(min_length=1, max_length=80)
    input: int = Field(ge=0, le=10**10)
    output: int = Field(ge=0, le=10**10)
    cacheCreation: int = Field(default=0, ge=0, le=10**10)
    cacheRead: int = Field(default=0, ge=0, le=10**10)


class RoutineUsage(BaseModel):
    sessionId: str = Field(min_length=1, max_length=80)
    label: str = Field(default="routine", max_length=100)
    models: list[RoutineModelUsage] = Field(min_length=1, max_length=8)


@router.post("/routine-usage")
async def record_routine_usage(body: RoutineUsage, request: Request):
    """A scheduled cloud routine reports the tokens its own session used (agent key only). Recorded as provider
    claude-routine, which the portfolio chart plots as its cost line."""
    _verify_agent_key(request)
    await schedule_log.reported(body.label)
    results = {}
    for item in body.models:
        results[item.model] = await report_token_usage_async(
            ai_provider="claude-routine", model_name=item.model, input_tokens=item.input, output_tokens=item.output,
            cache_creation_input_tokens=item.cacheCreation, cache_read_input_tokens=item.cacheRead,
            estimated_cost_usd=estimate_cost(item.model, item.input, item.output, item.cacheCreation, item.cacheRead),
            session_id=body.sessionId, endpoint=f"/market/routine-usage/{body.label}")
    failed = {model: status for model, status in results.items() if status not in (200, 201)}
    return {"recorded": len(results) - len(failed), "failed": failed}


@router.get("/routine-usage.py", response_class=PlainTextResponse)
async def routine_usage_script():
    """The reporting script, so a routine without a repository checkout can run `curl … | python3 - label`."""
    # Kept inside the package: the Docker image excludes the top-level scripts/ directory.
    return PlainTextResponse((Path(__file__).resolve().parents[1] / "public_scripts" / "report_routine_usage.py").read_text(encoding="utf-8"))


def _verify_agent_key(request: Request) -> None:
    key = request.headers.get("x-market-agent-key")
    expected = os.environ.get("MARKET_AGENT_KEY_SHA256", "").strip().lower()
    if not key or not expected or not hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), expected):
        raise HTTPException(status_code=401, detail="Invalid agent key")


class WatchNomination(BaseModel):
    code: str = Field(pattern=r"^\d{4}$")  # Taiwan stocks only: the custom area's data, history and analysis flow is Taiwan's
    name: str | None = Field(default=None, max_length=40)
    reason: str = Field(min_length=10, max_length=300)
    reportIds: list[str] = Field(min_length=1, max_length=10)
    conviction: str = Field(default="normal", pattern="^(normal|high)$")


class WeeklyOpportunity(BaseModel):
    code: str = Field(pattern=r"^\d{4}$")
    reportIds: list[str] = Field(min_length=2, max_length=10)
    reason: str = Field(min_length=10, max_length=180)
    risk: str = Field(min_length=1, max_length=100)
    macroReason: str = Field(min_length=1, max_length=100)
    macroSourceIds: list[str] = Field(min_length=1, max_length=5)


class WeeklyOpportunityBatch(BaseModel):
    proposals: list[WeeklyOpportunity] = Field(max_length=3)
    dryRun: bool = True


@router.post("/watch/weekly")
async def nominate_weekly_opportunities(body: WeeklyOpportunityBatch, request: Request):
    """GPT cloud job: preview by default; validate every proposal before any nomination."""
    if not body.dryRun:
        _verify_agent_key(request)
    from ..services.weekly_opportunities import week_key
    now = datetime.now(ZoneInfo("UTC"))
    try:
        nominations = await _validated_weekly([item.model_dump() for item in body.proposals], now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.dryRun:
        return {"week": week_key(now), "dryRun": True, "nominations": nominations, "results": []}
    results = []
    for nomination in nominations:
        # Reuse report visibility, contract verification, lifecycle and downstream history/analysis.
        results.append(await nominate_watch(WatchNomination(**nomination), request))
    return {"week": week_key(now), "dryRun": False, "results": results}


async def _validated_weekly(proposals: list[dict], now: datetime) -> list[dict]:
    """Check proposals against the public, ready report claims, the holdings and the macro snapshot as they are now."""
    from ..services.weekly_opportunities import validate_proposals
    claims = await asyncio.to_thread(market_reports_db.list_claims)
    macro = await market_macro_service.get(12)
    macro_ids = {item["code"] for item in macro.get("indicators", []) if item.get("history")}
    return validate_proposals(proposals, claims, _held_stock_codes(), macro_ids, now)


WEEKLY_INBOX_LIMIT = 10  # batches a week; the GPT job sends one, re-runs of the same text are deduplicated


class WeeklyProposalSubmission(BaseModel):
    proposals: list[WeeklyOpportunity] = Field(max_length=3)


class WeeklyProposalReview(BaseModel):
    action: str = Field(pattern="^(apply|reject)$")
    note: str = Field(default="", max_length=300)


@router.post("/watch/weekly/proposals")
async def submit_weekly_proposals(body: WeeklyProposalSubmission):
    """GPT cloud job hand-off, no key: the batch is validated and parked as pending. It changes nothing on the site;
    the keyed Claude routine reviews it (POST /watch/weekly/proposals/{id}/review)."""
    from ..services.weekly_opportunities import week_key
    now = datetime.now(ZoneInfo("UTC"))
    proposals = [item.model_dump() for item in body.proposals]
    if not proposals:
        return {"stored": False, "week": week_key(now), "detail": "No proposals this week"}
    try:
        await _validated_weekly(proposals, now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        row, stored = await asyncio.to_thread(market_weekly_proposals_db.submit, week_key(now), proposals, now,
                                              WEEKLY_INBOX_LIMIT)
    except InboxFull as exc:
        raise HTTPException(status_code=429, detail="This week's proposal inbox is full") from exc
    except Exception as exc:
        logger.exception("Weekly proposal save failed")
        raise HTTPException(status_code=503, detail="Proposal inbox unavailable") from exc
    return {"stored": stored, "id": row["id"], "week": row["week"], "status": row["status"]}


@router.get("/watch/weekly/proposals")
async def list_weekly_proposals(request: Request, status: str = "pending"):
    """For the reviewing routine (agent key): the text came from an unauthenticated post, so it is not public."""
    _verify_agent_key(request)
    try:
        rows = await asyncio.to_thread(market_weekly_proposals_db.list, None if status == "all" else status)
    except Exception as exc:
        logger.exception("Weekly proposal read failed")
        raise HTTPException(status_code=503, detail="Proposal inbox unavailable") from exc
    return {"proposals": rows}


@router.post("/watch/weekly/proposals/{proposal_id}/review")
async def review_weekly_proposal(proposal_id: str, body: WeeklyProposalReview, request: Request):
    """Agent key. 'apply' re-validates against today's evidence and nominates through POST /watch; 'reject' records
    why. A row is reviewed once."""
    _verify_agent_key(request)
    now = datetime.now(ZoneInfo("UTC"))
    row = await asyncio.to_thread(market_weekly_proposals_db.claim, proposal_id)
    if not row:
        exists = await asyncio.to_thread(market_weekly_proposals_db.get, proposal_id)
        raise HTTPException(status_code=409 if exists else 404,
                            detail="Proposal already reviewed" if exists else "Unknown proposal")

    async def finish(status: str, review: dict) -> dict:
        saved = await asyncio.to_thread(market_weekly_proposals_db.finish, proposal_id, status, review, now)
        return {"id": proposal_id, "status": saved["status"], **review}

    if body.action == "reject":
        return await finish("rejected", {"note": body.note})
    try:
        nominations = await _validated_weekly(row["proposals"], now)
    except ValueError as exc:
        return await finish("rejected", {"note": body.note, "detail": str(exc)})
    results = []
    try:
        for nomination in nominations:
            results.append(await nominate_watch(WatchNomination(**nomination), request))
    except HTTPException as exc:  # earlier stocks in the batch may be in; the routine re-reads GET /watch
        return await finish("failed", {"note": body.note, "detail": str(exc.detail), "results": results})
    return await finish("applied", {"note": body.note, "results": results})


def _held_stock_codes() -> set[str]:
    return {str(item.get("code", "")).upper() for item in market_dashboard_db.latest_auto().get("positions", [])}


@router.post("/watch")
async def nominate_watch(body: WatchNomination, request: Request):
    """The analyst, after reading research reports, nominates a stock for the custom area. Agent key only.
    Entry needs two different reports (or conviction 'high'); see services/market_watch.py for how long it stays."""
    _verify_agent_key(request)
    held = _held_stock_codes()
    if body.code in held:
        raise HTTPException(status_code=422, detail=f"{body.code} is already a holding")
    for report_id in dict.fromkeys(body.reportIds):
        found = await asyncio.to_thread(market_reports_db.get_report, report_id)
        if not found or found[0].get("visibility") != "public" or found[0].get("status") != "ready":
            raise HTTPException(status_code=422, detail=f"Report {report_id} is not a public, ready report")
    name = (body.name or "").strip()
    try:
        matches = await shioaji_market_service.search_contracts(body.code, "stock")
    except Exception:
        matches = []
    match = next((item for item in matches if item["code"].upper() == body.code), None) or await asyncio.to_thread(
        market_dashboard_db.find_candidate, "stock", body.code)
    if not match:
        raise HTTPException(status_code=422, detail=f"Unknown Taiwan stock: {body.code}")
    now = datetime.now(ZoneInfo("UTC"))
    mentions = [{"at": now.isoformat(), "source": report_id, "conviction": body.conviction, "reason": body.reason.strip()}
                for report_id in dict.fromkeys(body.reportIds)]
    try:
        rows, promoted = await asyncio.to_thread(market_watch_db.nominate, body.code, "TW", match["name"] or name, mentions, now, held)
    except Exception as exc:
        logger.exception("Watch list save failed")
        raise HTTPException(status_code=503, detail="Watch list unavailable") from exc
    if promoted:  # new in the custom area: fetch its history and write its first analysis now, not at the next scheduled run
        await market_history_collector.enqueue_codes(promoted)
        start_added_analysis([{"code": code, "name": match["name"], "productType": "stock"} for code in promoted])
    status = next(row["status"] for row in rows if row["code"] == body.code)
    return {"code": body.code, "status": status, "promoted": body.code in promoted}


@router.delete("/watch/{code}")
async def dismiss_watch(code: str, _claims: dict = Depends(require_manage_users_request)):
    """Owner only: take a stock the analyst found out of the custom area. Reports mentioning it again do not bring it back."""
    code = code.strip().upper()
    try:
        removed = await asyncio.to_thread(market_watch_db.dismiss, code, None, _held_stock_codes())
    except Exception as exc:
        logger.exception("Watch list dismiss failed")
        raise HTTPException(status_code=503, detail="Watch list unavailable") from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"{code} is not on the AI watch list")
    return {"code": code, "status": "dismissed"}


class UsWatchNomination(BaseModel):
    symbol: str = Field(pattern=r"^[A-Za-z][A-Za-z.]{0,5}$")
    name: str | None = Field(default=None, max_length=60)
    reason: str = Field(min_length=10, max_length=300)


@router.get("/us-watch", **public_data("美股滾動追蹤清單：強勢股、財報前後與分析師提名", "美股追蹤清單"))
async def get_us_watch():
    """Public: the rolling US watch list (docs/US_WATCH.md) with why each stock is there and when it would leave."""
    from ..databases.us_watch_db import us_watch_db
    from ..services import us_watch
    try:
        rows = await asyncio.to_thread(us_watch_db.load)
    except Exception as exc:
        logger.exception("US watch list read failed")
        raise HTTPException(status_code=503, detail="US watch list unavailable") from exc
    return {"watching": us_watch.visible(rows), "rules": {"strongPct": us_watch.STRONG_PCT, "minMarketCap": us_watch.MIN_MARKET_CAP,
            "earningsMinCap": us_watch.EARNINGS_MIN_CAP, "earningsLeadDays": us_watch.EARNINGS_LEAD_DAYS, "ttlDays": us_watch.TTL_DAYS}}


@router.get("/tw-watch", **public_data("台股漲多追蹤清單：全市場漲 5% 以上且成交 5 億以上", "台股漲多清單"))
async def get_tw_watch():
    """Public: the strong Taiwan stocks being followed (docs/TW_WATCH.md)."""
    from ..databases.us_watch_db import tw_watch_db
    from ..services import tw_watch
    try:
        rows = await asyncio.to_thread(tw_watch_db.load)
    except Exception as exc:
        logger.exception("Taiwan strong-stock list read failed")
        raise HTTPException(status_code=503, detail="Taiwan strong-stock list unavailable") from exc
    return {"watching": tw_watch.visible(rows), "rules": {"strongPct": tw_watch.STRONG_PCT, "minTurnover": tw_watch.MIN_TURNOVER,
            "maxFollowed": tw_watch.MAX_FOLLOWED, "ttlDays": tw_watch.TTL_DAYS}}


@router.post("/us-watch")
async def nominate_us_watch(body: UsWatchNomination, request: Request):
    """Agent key: the US routine adds a stock it found (strong theme, read-through to holdings). Entering sends Telegram."""
    _verify_agent_key(request)
    from ..databases.us_watch_db import us_watch_db
    from ..services import us_watch
    now = datetime.now(ZoneInfo("America/New_York"))
    try:
        rows, entered = us_watch.nominate(await asyncio.to_thread(us_watch_db.load), body.symbol, body.name or "", body.reason, now)
        await asyncio.to_thread(us_watch_db.save, rows)
    except Exception as exc:
        logger.exception("US watch list save failed")
        raise HTTPException(status_code=503, detail="US watch list unavailable") from exc
    for row in entered:
        await asyncio.to_thread(telegram_notify.send, "move_quiet", *us_watch.entry_message(row))
    symbol = body.symbol.upper()
    return {"symbol": symbol, "entered": any(row["symbol"] == symbol for row in entered),
            "watching": [row["symbol"] for row in rows]}


@router.get("/watch", **public_data("AI 觀察名單：觀察中與候選的標的", "AI 觀察名單"))
async def get_watch():
    """Public: the stocks in the custom area because of the analyst's reading, and the candidates still waiting."""
    try:
        return {"watching": await asyncio.to_thread(market_watch_db.current, None, _held_stock_codes()),
                "candidates": await asyncio.to_thread(market_watch_db.candidates)}
    except Exception as exc:
        logger.exception("Watch list read failed")
        raise HTTPException(status_code=503, detail="Watch list unavailable") from exc


class PriceTargetUpdate(BaseModel):
    actions: list[dict] = Field(min_length=1, max_length=50)


def price_target_identity(code: str, market: str) -> tuple[str, str]:
    code, market = code.strip().upper(), market.strip().upper()
    if not re.fullmatch(r"[A-Z0-9.-]{1,24}", code) or market not in market_price_targets.MARKET_CURRENCY:
        raise HTTPException(status_code=422, detail="Invalid instrument identity")
    return code, market


@router.get("/dashboard/targets/{code}", **public_data("券商目標價、共識與相關報告觀點", "行情與標的"))
async def get_price_targets(code: str, market: str = "TW"):
    """Broker target prices (per broker and consensus) from Yahoo Finance and the AI routine's sourced news."""
    code, market = price_target_identity(code, market)
    try:
        data = await asyncio.to_thread(market_price_target_db.read, code, market)
    except Exception as exc:
        logger.exception("Price target read failed")
        raise HTTPException(status_code=503, detail="Price target database unavailable") from exc
    return {"code": code, "market": market, "currency": market_price_targets.MARKET_CURRENCY[market], **data,
            "views": await asyncio.to_thread(report_views, code, market),
            "writeMethod": "PUT", "writeAccess": "owner or X-Market-Agent-Key",
            "instructions": "Add broker targets found in news: actions[] of {firm, date YYYY-MM-DD, target, rating?, "
                "previousTarget?, sourceUrl, thesis? (the broker's reasoning, max 300 chars), reportId? (library report)}. "
                "Only targets stated in the article; same firm and date replaces."}


def report_views(code: str, market: str) -> list[dict]:
    """Public report claims about this stock, dated by the report's publication (or the claim's data date), newest first.

    Claims name Taiwan stocks by number and others as CODE-MARKET (LITE-US); some reports use the bare ticker."""
    aliases = [code] if market == "TW" else [f"{code}-{market}", code]
    views, seen = [], set()
    try:
        for alias in aliases:
            for claim in market_reports_db.list_claims(code=alias):
                key = (claim["report_id"], claim["page"], claim["claim"])
                if key in seen:
                    continue
                seen.add(key)
                # Date of the view: the publication date, else the claim's data cut-off, else the day it was recorded here.
                date, kind = next(((value, name) for value, name in ((claim["published_at"], "published"), (claim["as_of"], "data"),
                                                                     ((claim.get("received_at") or "")[:10] or None, "recorded")) if value), (None, None))
                views.append({"reportId": claim["report_id"], "title": claim["title"], "publisher": claim["publisher"],
                              "date": date, "dateKind": kind, "sourceUrl": claim.get("source_url"), "page": claim["page"],
                              "dimension": claim["dimension"], "direction": claim["direction"],
                              "claim": claim["claim"], "evidence": claim["evidence"]})
    except Exception:
        logger.exception("Report views for %s %s unavailable", code, market)
        return []
    return sorted(views, key=lambda view: view["date"] or "", reverse=True)


@router.put("/dashboard/targets/{code}")
async def put_price_targets(code: str, body: PriceTargetUpdate, market: str = "TW",
                            editor: str = Depends(analysis_editor)):
    code, market = price_target_identity(code, market)
    try:
        actions = market_price_targets.validate_routine_actions(body.actions, datetime.now(ZoneInfo("Asia/Taipei")).date())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        saved = await asyncio.to_thread(market_price_target_db.save_actions, code, market,
                                        market_price_targets.MARKET_CURRENCY[market], actions, source="ai-routine")
    except Exception as exc:
        logger.exception("Price target save failed")
        raise HTTPException(status_code=503, detail="Price target database unavailable") from exc
    logger.info("Price targets for %s %s written by %s: %d", code, market, editor, saved)
    return {"saved": saved}


@router.get("/dashboard/macro/nodes", **public_data("總經邏輯鏈各節點的判讀", "總體經濟"))
async def list_macro_node_analyses():
    """Every macro logic-chain node's current analysis, so the dashboard loads them in one request."""
    try:
        return {"analyses": await asyncio.to_thread(market_ai_analysis_db.list, "macro-node")}
    except Exception as exc:
        logger.exception("Macro node analysis list failed")
        raise HTTPException(status_code=503, detail="Analysis database unavailable") from exc


@router.get("/dashboard/research", **public_data("所有標的的研究圖紀錄", "AI 分析與研究"))
async def list_market_research():
    """All stored research maps, including instruments no longer held (records are never deleted)."""
    try:
        return {"records": await asyncio.to_thread(list_research, market_ai_analysis_db)}
    except Exception as exc:
        logger.exception("Research list failed")
        raise HTTPException(status_code=503, detail="Analysis database unavailable") from exc


@router.get("/dashboard/industries", **public_data("產業分組", "AI 分析與研究"))
async def list_market_industries(code: str | None = None):
    """Industry groups (族群) with their member stocks; with ?code= only the groups that stock belongs to."""
    if code is not None and not re.fullmatch(r"[A-Z0-9]{1,12}(-[A-Z]{2})?", code.strip().upper()):
        raise HTTPException(status_code=422, detail="Invalid record code")
    try:
        groups = await asyncio.to_thread(market_industry_db.groups_for, code.strip().upper()) if code else             await asyncio.to_thread(market_industry_db.list_groups)
    except Exception as exc:
        logger.exception("Industry groups unavailable")
        raise HTTPException(status_code=503, detail="Industry database unavailable") from exc
    return {"groups": groups}


@router.get("/dashboard/ranking", **public_data("追蹤清單的長線價值與現在 CP 值排行（跨產業）", "AI 分析與研究"))
async def get_company_ranking(request: Request):
    """Every company on the tracking lists with two scores of 0-100 (docs/COMPANY_RANKING.md). Holdings that are on no list only for a signed-in account."""
    from ..services.company_ranking_data import company_ranking
    from ..services.holdings_visibility import sees_all_holdings
    try:
        found = await asyncio.to_thread(company_ranking.read, await sees_all_holdings(request))
    except Exception as exc:
        logger.exception("Company ranking unavailable")
        raise HTTPException(status_code=503, detail="Company ranking unavailable") from exc
    if not found:
        raise HTTPException(status_code=503, detail="The first ranking is still being made")
    return found


@router.get("/dashboard/peers", **public_data("同業比較：各產業分組與更新狀態", "AI 分析與研究"))
async def list_peer_comparisons():
    """Groups with a comparison table; due groups (new, a week old, or changed members) come first."""
    from ..services.peer_comparison import peer_comparison
    try:
        return {"groups": await asyncio.to_thread(peer_comparison.overview)}
    except Exception as exc:
        logger.exception("Peer comparisons unavailable")
        raise HTTPException(status_code=503, detail="Peer comparisons unavailable") from exc


@router.get("/dashboard/peers/{group_id}", **public_data("單一產業分組的同業比較表", "AI 分析與研究"))
async def get_peer_comparison(group_id: str):
    """Figures from stored prices and filings plus the AI-written rows. Saved with PUT /dashboard/analysis/{group}?productType=peer."""
    from ..services.peer_comparison import peer_comparison
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,47}", group_id):
        raise HTTPException(status_code=422, detail="Invalid group id")
    try:
        found = await peer_comparison.group(group_id)
    except Exception as exc:
        logger.exception("Peer comparison unavailable")
        raise HTTPException(status_code=503, detail="Peer comparison unavailable") from exc
    if not found:
        raise HTTPException(status_code=404, detail="Unknown industry group")
    return found


@router.get("/dashboard/company-names", **public_data("公司中文簡稱對英文簡稱（交易所公開資料，每天更新）", "行情與標的"))
async def list_company_names():
    """{Chinese name: English name}: every Taiwan company from the exchanges, plus the foreign ones in the industry groups."""
    from ..services.english_names import english_names, overseas_names
    names = dict(await asyncio.to_thread(english_names.by_chinese_name))
    try:
        members = {m["recordCode"]: m["name"] for group in await asyncio.to_thread(market_industry_db.list_groups)
                   for m in group["members"] if "-" in m["recordCode"] and not str(m["name"]).isascii()}
        found = await asyncio.to_thread(overseas_names, sorted(members))
        names.update({members[code]: name for code, name in found.items()})
    except Exception:
        logger.warning("Foreign company names unavailable", exc_info=True)
    return {"names": names}


@router.get("/dashboard/industries/unclassified", **public_data("尚未歸入任何產業分組的持股", "AI 分析與研究"))
async def list_unclassified_holdings(everything: bool = Depends(sees_all_holdings)):
    """Stock holdings that belong to no industry group. The scheduled routine files each one into a group (or a new
    one) on its next run, so the holdings list never keeps an 未分類 section for long."""
    try:
        positions = (await asyncio.to_thread(market_dashboard_db.latest_auto))["positions"]
        if not everything:
            await asyncio.to_thread(attach_underlying, positions)
            positions = [item for item in positions if instrument(item) in largest(positions)]
        grouped = {member["recordCode"] for group in await asyncio.to_thread(market_industry_db.list_groups)
                   for member in group["members"]}
    except Exception as exc:
        logger.exception("Unclassified holdings unavailable")
        raise HTTPException(status_code=503, detail="Industry database unavailable") from exc
    holdings = []
    for item in positions:
        if item.get("productType", "stock") != "stock":
            continue
        market = (item.get("market") or "TW").upper()
        code = item["code"].upper() if market == "TW" else f"{item['code'].upper()}-{market}"
        if code not in grouped and code not in {row["recordCode"] for row in holdings}:
            holdings.append({"recordCode": code, "market": market, "name": item.get("name") or code})
    return {"holdings": holdings}


@router.put("/dashboard/industries/{group_id}")
async def put_market_industry(group_id: str, body: dict, editor: str = Depends(analysis_editor)):
    if body.get("id") != group_id:
        raise HTTPException(status_code=422, detail="Group id in the body must match the URL")
    try:
        validate_group(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if editor == AGENT_EDITOR:
        # The routine files unclassified holdings: it may create a group or add members, never drop one.
        current = await asyncio.to_thread(market_industry_db.group, group_id)
        kept = {member["recordCode"] for member in body["members"]}
        if current and any(member["recordCode"] not in kept for member in current["members"]):
            raise HTTPException(status_code=403, detail="The agent key can only add members to a group")
    try:
        return {"group": await asyncio.to_thread(market_industry_db.save_group, body), "saved": True}
    except Exception as exc:
        logger.exception("Industry group save failed")
        raise HTTPException(status_code=503, detail="Industry database unavailable") from exc


@router.get("/dashboard/sector-links", **public_data("跨市場聯動通知的類股（美股與台股成員）", "AI 分析與研究"))
async def list_sector_links():
    """Sectors watched for a joint US and Taiwan rise (docs/SECTOR_LINKAGE.md)."""
    try:
        return {"sectors": await asyncio.to_thread(sector_link_db.list)}
    except Exception as exc:
        logger.exception("Sector links unavailable")
        raise HTTPException(status_code=503, detail="Sector database unavailable") from exc


@router.put("/dashboard/sector-links/{sector_id}")
async def put_sector_link(sector_id: str, body: dict, editor: str = Depends(analysis_editor)):
    """Create or replace one sector."""
    if body.get("id") != sector_id:
        raise HTTPException(status_code=422, detail="Sector id in the body must match the URL")
    try:
        sector = validate_sector(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        if editor == AGENT_EDITOR:
            current = await asyncio.to_thread(sector_link_db.get, sector_id) or {"us": [], "tw": []}
            if any(m["symbol"] not in {n["symbol"] for n in sector["us"]} for m in current["us"]) or \
                    any(m["code"] not in {n["code"] for n in sector["tw"]} for m in current["tw"]):
                raise HTTPException(status_code=403, detail="The agent key can only add members to a sector")
        return {"sector": await asyncio.to_thread(sector_link_db.save, sector), "saved": True}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Sector link save failed")
        raise HTTPException(status_code=503, detail="Sector database unavailable") from exc


@router.delete("/dashboard/sector-links/{sector_id}")
async def delete_sector_link(sector_id: str, editor: str = Depends(analysis_editor)):
    if editor == AGENT_EDITOR:
        raise HTTPException(status_code=403, detail="The agent key cannot delete a sector")
    try:
        await asyncio.to_thread(sector_link_db.delete, sector_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown sector") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Sector link delete failed")
        raise HTTPException(status_code=503, detail="Sector database unavailable") from exc
    return {"deleted": sector_id}


@router.get("/dashboard/market-sizes", **public_data("各標的所屬市場的總規模（TAM）與出處", "AI 分析與研究"))
async def list_market_sizes(code: str | None = None):
    """Markets with their latest and previous size estimate; with ?code= only the markets that stock sells into.
    `line` is the sentence analyses and posts use. docs/MARKET_SIZE.md"""
    from ..databases import market_size_db as sizes
    if code is not None and not sizes.RECORD_CODE.fullmatch(code.strip().upper()):
        raise HTTPException(status_code=422, detail="Invalid record code")
    try:
        markets = await asyncio.to_thread(sizes.market_size_db.markets_for, code) if code else             await asyncio.to_thread(sizes.market_size_db.list_markets)
    except Exception as exc:
        logger.exception("Market sizes unavailable")
        raise HTTPException(status_code=503, detail="Market size database unavailable") from exc
    return {"markets": [{**m, "line": sizes.size_line(m) if m.get("latest") else None} for m in markets]}


@router.put("/dashboard/market-sizes/{market_id}")
async def put_market_size(market_id: str, body: dict, editor: str = Depends(analysis_editor)):
    """Add a sourced size estimate (and the stocks selling into the market). Estimates are append-only."""
    from ..databases import market_size_db as sizes
    if body.get("id") != market_id:
        raise HTTPException(status_code=422, detail="Market id in the body must match the URL")
    try:
        sizes.validate_market(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        market = await asyncio.to_thread(sizes.market_size_db.save, body, editor)
    except Exception as exc:
        logger.exception("Market size save failed")
        raise HTTPException(status_code=503, detail="Market size database unavailable") from exc
    return {"market": {**market, "line": sizes.size_line(market)}, "saved": True}


def _today_taipei():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Taipei")).date()


@router.get("/dashboard/sec/{code}/filings", **public_data("美股公司近期 SEC 申報清單（8-K、10-Q、10-K、Form 4 等，含原文連結）", "行情與標的"))
async def get_sec_filings(code: str, forms: str | None = None, limit: int = 20):
    """Recent EDGAR filings of a U.S. company, read through maya-sawa for clients that cannot reach sec.gov. docs/SEC_READER.md"""
    from ..services import sec_reader
    if not re.fullmatch(r"[A-Za-z0-9.\-]{1,10}", code):
        raise HTTPException(status_code=422, detail="Invalid ticker")
    wanted = {f.strip().upper() for f in forms.split(",")} & sec_reader.FORMS if forms else None
    try:
        return await asyncio.to_thread(sec_reader.recent_filings, code, wanted, limit)
    except Exception as exc:
        logger.warning("SEC filings unavailable for %s: %s", code, exc)
        raise HTTPException(status_code=503, detail="SEC filings unavailable") from exc


@router.get("/dashboard/sec/document", **public_data("SEC 申報原文轉純文字（只限 www.sec.gov/Archives/edgar/data）", "行情與標的"))
async def get_sec_document(url: str):
    """One SEC archive document as plain text, or a filing's file list for .../index.json. docs/SEC_READER.md"""
    from ..services import sec_reader
    if not sec_reader.allowed_document_url(url):
        raise HTTPException(status_code=422, detail="Only www.sec.gov/Archives/edgar/data documents are allowed")
    try:
        return await asyncio.to_thread(sec_reader.document, url)
    except Exception as exc:
        logger.warning("SEC document unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="SEC document unavailable") from exc


@router.get("/dashboard/trend-turn", **public_data("台股多空轉折：年線、均線、量價、外資、融資條件與關鍵點位", "行情與標的"))
async def get_trend_turn():
    """Bull/bear turning-point conditions for the TAIEX, each judged 偏空/偏多/中性, with the average levels that
    decide them. docs/TREND_TURN.md"""
    from ..services import trend_turn
    try:
        txf = await shioaji_market_service.get_taiex_futures_quote()
    except Exception:
        txf = None
    try:
        return await asyncio.to_thread(trend_turn.load, _today_taipei(), txf)
    except Exception as exc:
        logger.exception("Trend turn unavailable")
        raise HTTPException(status_code=503, detail="Trend turn data unavailable") from exc


@router.get("/dashboard/institutional-total", **public_data("三大法人現貨買賣超（全市場，證交所）", "行情與標的"))
async def get_institutional_total(days: int = 30):
    """Market-wide net buying/selling of foreign, trust and dealer in the cash market (TWD), oldest first, with the
    latest day's verdict (大買超/買超/持平/賣超/大賣超) and the sentence used in messages. docs/INSTITUTIONAL_TOTAL.md"""
    from ..services import institutional_total as total
    try:
        points = await asyncio.to_thread(total.recent_points, _today_taipei(), max(5, min(days, 120)))
    except Exception as exc:
        logger.exception("Institutional total unavailable")
        raise HTTPException(status_code=503, detail="Institutional total database unavailable") from exc
    described = total.describe(points)
    return {"points": points, "latest": total.classify(points), "line": described[0] if described else None,
            "source": "twse:BFI82U"}


@router.get("/dashboard", **public_data("儀表板標的清單與即時報價（固定、自動、自訂、AI 觀察）", "行情與標的"))
async def read_market_dashboard(everything: bool = Depends(sees_all_holdings)):
    """Quotes and lists. `automatic` is what the founder holds, largest first: the first three without signing in
    (`more` says how many are left out), all of them when signed in. Never account values."""
    board = await get_market_dashboard()
    return board if everything else visitor_dashboard(board)


async def get_market_dashboard():
    auto = market_dashboard_db.latest_auto()
    custom = market_dashboard_db.custom_symbols()
    seen: set[tuple[str, ...]] = set()
    # The cached IBKR snapshot (read-only, refreshed by its own loop) tells which codes are overseas holdings,
    # including selections stored before rows carried a market.
    try:
        ibkr_snapshot = await ibkr_market_service.get_snapshot()
    except Exception as exc:
        ibkr_snapshot = {}
        logger.info("IBKR cached market quotes unavailable: %s", exc)
    ibkr_stocks = [position for position in ibkr_snapshot.get("positions", [])
                   if str(position.get("assetClass") or "").upper() == "STK" and position.get("code")]
    ibkr_markets = {str(position["code"]).upper(): market_for_currency(position.get("currency")) for position in ibkr_stocks}
    auto_rows = []
    for item in auto["positions"]:
        item = {**item, "market": item.get("market") or ibkr_markets.get(item["code"].upper(), "TW")}
        key = (item["code"].upper(), item["market"])
        if key not in seen:
            seen.add(key)
            auto_rows.append(item)
    custom_rows = []
    for item in custom:
        item = {**item, "market": item.get("market") or "TW"}  # custom picks come from the Taiwan contract search
        key = (item["productType"], item["code"].upper())
        if key not in seen:
            seen.add(key)
            custom_rows.append(item)
    # Stocks the analyst found in research reports sit in the custom area until the reports move on (see market_watch).
    watched = await asyncio.to_thread(market_dashboard_db.watch_symbols)
    custom_rows = market_watch.merge_into_custom(custom_rows, watched, taken={("stock", item["code"].upper()) for item in auto_rows})
    # Quotes are keyed by (productType, code, market): Shioaji only quotes Taiwan instruments.
    quotes: dict[tuple[str, str, str], dict] = {}
    try:
        rows = await shioaji_market_service.get_dashboard_quotes([item for item in auto_rows + custom_rows if item["market"] == "TW"])
        quotes = {(item["productType"], item["symbol"].upper(), "TW"): item for item in rows}
    except Exception as exc:
        logger.info("Market selection quotes unavailable: %s", exc)
    # The authenticated IBKR gateway refresh loop owns upstream calls. Public
    # dashboard reads only the cached snapshot and expose quote fields, never
    # account quantities, market values, or account identifiers.
    # IBKR quotes its own holdings under their own market, so they never replace a Taiwan quote.
    for position in ibkr_stocks:
        code = str(position.get("code") or "").upper()
        key = ("stock", code, market_for_currency(position.get("currency")))
        if key in quotes or not code or not position.get("lastPrice"):
            continue
        from ..services.ibkr_research import dashboard_quote, ibkr_research_collector
        persisted = None
        if position.get('conid'):
            try:
                persisted = await asyncio.to_thread(ibkr_research_collector.db.latest, code, key[2], 'quote')
            except Exception:
                logger.warning('Persisted IBKR quote unavailable; using position valuation')
        quotes[key] = dashboard_quote(position, ibkr_snapshot.get('fetchedAt'), persisted)
    # IBKR logged out: the stored free quote is newer than the broker's last one, so it takes over (docs/DATA_SOURCES.md).
    from ..services.price_fallback import get_price_fallback, newer_quote
    overseas = [item for item in auto_rows if item["productType"] == "stock" and item["market"] not in {"TW", "CRYPTO"}]
    stored = await asyncio.to_thread(get_price_fallback().read, [(item["market"], item["code"].upper()) for item in overseas])
    for item in overseas:
        key = ("stock", item["code"].upper(), item["market"])
        quotes[key] = newer_quote(quotes.get(key), stored.get((item["market"], key[1])), item)
    try:
        txf = await shioaji_market_service.get_taiex_futures_quote()
    except Exception:
        txf = None
    # Stock futures must always resolve to their underlying stock (charts, chips, fundamentals all use it).
    # A live quote carries underlyingCode; when Shioaji is unavailable fall back to the persisted snapshots.
    await asyncio.to_thread(attach_underlying, auto_rows + custom_rows, list(quotes.values()))

    quotes.update(await asyncio.to_thread(crypto_quotes, auto_rows))

    def expose(item: dict) -> dict:
        return {**item, "quote": quotes.get((item["productType"], item["code"].upper(), item["market"]))}
    return {
        "fixed": {"code": "TXF", "name": "TAIEX Futures · front month", "productType": "futures", "quote": txf},
        "automatic": {"snapshotAt": auto["snapshotAt"], "positions": [expose(item) for item in auto_rows]},
        "custom": [expose(item) for item in custom_rows],
        "customLimit": 5,
    }


def crypto_quotes(rows: list[dict]) -> dict[tuple[str, str, str], dict | None]:
    """Persisted Binance quotes for held coins; never calls Binance."""
    from ..services import binance_market
    quotes = {}
    for item in rows:
        if item.get("market") != binance_market.MARKET:
            continue
        code = item["code"].upper()
        try:
            persisted = binance_market.binance_market_collector.db.latest(code, binance_market.MARKET, "quote")
        except Exception:
            logger.warning("Persisted Binance quote unavailable")
            persisted = None
        quotes[("crypto", code, binance_market.MARKET)] = binance_market.dashboard_quote(code, persisted)
    return quotes


@router.get("/dashboard/status", **public_data("大盤今日狀態（即時漲跌、量能、本益比）", "行情與標的"))
async def get_market_status():
    """Today's TAIEX move, whether it came with heavy volume, and a falling market P/E; empty when there is nothing to say today."""
    from ..services.market_status import market_status_service
    try:
        txf = await shioaji_market_service.get_taiex_futures_quote()   # the night session's move; a missing quote just means no night line
    except Exception:
        txf = None
    try:
        return await asyncio.to_thread(market_status_service.get, None, txf)
    except Exception as exc:
        logger.exception("Market status request failed")
        raise HTTPException(status_code=502, detail="Market status is temporarily unavailable") from exc


@router.get("/conferences/{code}", **public_data("個股歷次法說會與簡報重點", "行情與標的"))
async def get_investor_conferences(code: str, limit: int = 6):
    """Past and upcoming investor conferences (MOPS) of a followed Taiwan stock, newest first, with the deck's key points.
    `reference` is the one an analysis should cite (newest with key points). docs/INVESTOR_CONFERENCES.md"""
    if not re.fullmatch(r"\d{4,6}", code):
        raise HTTPException(status_code=422, detail="Taiwan stock code expected")
    from ..databases.investor_conference_db import investor_conference_db
    from ..services.investor_conferences import deck_url, pick_reference, reference_line
    try:
        rows = await asyncio.to_thread(investor_conference_db.for_code, code, min(max(limit, 1), 20))
    except Exception as exc:
        logger.exception("Investor conferences unavailable")
        raise HTTPException(status_code=503, detail="Investor conferences unavailable") from exc
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    held = [r for r in rows if r["heldOn"] <= today]
    reference = pick_reference(held)
    shape = lambda r: {**{k: v for k, v in r.items() if k != "summarisedAt"}, "heldOn": r["heldOn"].isoformat(),
                       "deckUrl": deck_url(r.get("deckZh")), "upcoming": r["heldOn"] > today}
    return {"code": code, "conferences": [shape(r) for r in rows],
            "reference": {**shape(reference), "line": reference_line(reference)} if reference else None}


@router.get("/dashboard/events", **public_data("近期營收／財報發布與法說會", "行情與標的"))
async def read_market_dashboard_events(everything: bool = Depends(sees_all_holdings)):
    """Recent revenue/report releases, upcoming investor conferences, volume spikes and insider filings of the founder's
    three largest holdings (`more` says how many events are left out); of every followed stock when signed in."""
    answer = await get_market_dashboard_events()
    if everything:
        return answer
    held = await asyncio.to_thread(lambda: attach_underlying(market_dashboard_db.latest_auto()["positions"]))
    return visitor_events(answer, held, [*market_dashboard_db.custom_symbols(), *market_dashboard_db.watch_symbols()])


async def get_market_dashboard_events():
    """The full event list, for the server's own checks of the daily draft."""
    from ..services.market_company_events import event_symbols
    symbols = event_symbols(market_dashboard_db, datetime.now(ZoneInfo("Asia/Taipei")))
    quote_rows: list = []
    try:
        quote_rows = await shioaji_market_service.get_dashboard_quotes(shioaji_market_service.quote_selection(symbols))
        await asyncio.to_thread(attach_underlying, symbols, quote_rows)
    except Exception as exc:
        logger.info("Unable to resolve company underlyings for event targets: %s", exc)
    codes: set[str] = set()
    japan: dict[str, dict] = {}   # Tokyo stocks can share digits with Taiwan codes (6857), so they are ranked on their own
    for item in symbols:
        if item.get("productType") == "stock" and str(item.get("market") or "TW").upper() == "JP":
            japan[str(item.get("code", "")).strip().upper()] = {"code": item.get("code"), "name": item.get("name")}
        elif item.get("productType") == "stock":
            codes.add(str(item.get("code", "")).strip())
        elif item.get("underlyingCode"):
            codes.add(str(item["underlyingCode"]).strip())
    try:
        from ..services.market_company_events import live_volumes_from_quotes
        # Today's running volume (when the quote is from today) lets a spike show while the day is still trading.
        live = live_volumes_from_quotes(quote_rows, datetime.now(ZoneInfo("Asia/Taipei")).date())
        return await market_company_events_service.get(sorted(codes), live_volumes=live, japan=list(japan.values()))
    except Exception as exc:
        logger.exception("Market company events request failed")
        raise HTTPException(status_code=502, detail="Company events are temporarily unavailable") from exc


@router.get("/dashboard/macro", **public_data("總體經濟指標序列", "總體經濟"))
async def get_market_macro_dashboard(historyMonths: int = 24):
    """Persisted macro indicators and release calendar. GET never calls upstream providers."""
    if not MACRO_ENABLED:
        return {"status": "disabled", "enabled": False, "displayTimezone": "Asia/Taipei",
                "indicators": [], "events": [], "sources": [], "configuration": {"feature": "disabled"}}
    if historyMonths < 12 or historyMonths > 60:
        raise HTTPException(status_code=422, detail="historyMonths must be between 12 and 60")
    try:
        return await market_macro_service.get(historyMonths)
    except Exception as exc:
        logger.exception("Market macro snapshot failed")
        raise HTTPException(status_code=503, detail="Macroeconomic data is temporarily unavailable") from exc


@router.get("/dashboard/inflation-breadth", **public_data("美國通膨擴散：PCE 有多少項目年漲 3% 以上", "總體經濟"))
async def get_inflation_breadth():
    """Share of U.S. consumer items rising at least 3% a year, by number and by spending, with every item (docs/INFLATION_BREADTH.md)."""
    try:
        found = await asyncio.to_thread(market_macro_module.market_macro_db.load_cached_payload, market_macro_module.BREADTH_CODE)
    except Exception as exc:
        logger.exception("Inflation breadth unavailable")
        raise HTTPException(status_code=503, detail="Inflation breadth is temporarily unavailable") from exc
    if not found:
        raise HTTPException(status_code=503, detail="The first reading is still being made")
    return {key: value for key, value in found.items() if key not in {"code", "lastModified"}}


@router.get("/dashboard/volatility/live", **public_data("美國 VIX 與 VIX 期貨替代指標的即時值", "總體經濟"))
async def get_volatility_live():
    """Latest U.S. VIX and the VIXY stand-in; each is null when its source is down. Cached 30 seconds. The Taiwan VIX is daily only."""
    from ..services.volatility import volatility_live
    return await asyncio.to_thread(volatility_live.get)


@router.get("/dashboard/brief", **public_data("持股籌碼摘要", "AI 分析與研究"))
async def get_market_brief(format: str = "json", lang: str = "zh", everything: bool = Depends(sees_all_holdings)):
    """Agent-readable chip summary of the founder's holdings: the three largest without signing in, all when signed in.
    Codes only, never account values."""
    brief = await market_brief_service.get()
    brief = brief if everything else visitor_brief(brief)
    if format == "md":
        return PlainTextResponse(brief_markdown(brief, "en" if lang == "en" else "zh"), media_type="text/markdown; charset=utf-8")
    return brief


@router.get("/dashboard/search")
async def search_market_contracts(q: str, productType: str | None = None,
                                 _claims: dict = Depends(require_manage_users_request)):
    if productType not in (None, "stock", "futures"):
        raise HTTPException(status_code=422, detail="productType must be stock or futures")
    try:
        results = await shioaji_market_service.search_contracts(q[:40], productType)
        # Searchable Shioaji contracts form the candidate universe until
        # external source-list ingestion is configured and verified.
        market_dashboard_db.record_candidates("shioaji-search", results)
        return {"results": results}
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail={"code": "not_configured", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Market contract search failed")
        raise HTTPException(status_code=502, detail="Market contract search unavailable") from exc


@router.get("/dashboard/custom")
async def get_market_dashboard_custom(_claims: dict = Depends(require_manage_users_request)):
    return {"symbols": market_dashboard_db.custom_symbols(), "limit": 5}


@router.get("/dashboard/candidates")
async def get_market_dashboard_candidates(q: str = "", limit: int = 100,
                                         _claims: dict = Depends(require_manage_users_request)):
    return {"results": market_dashboard_db.list_candidates(q[:40], min(max(limit, 1), 200))}


@router.get("/dashboard/history/{code}", **public_data("個股日線與籌碼歷史（最多五年）", "行情與標的", schema=public_schemas.HISTORY, examples=public_schemas.HISTORY_EXAMPLES))
async def get_market_dashboard_history(code: str, start: date | None = None, end: date | None = None,
                                      view: str = "daily"):
    """Public daily price and chip history; no account or portfolio fields are exposed."""
    normalized = code.strip().upper()
    if not normalized or len(normalized) > 24 or not normalized.replace("-", "").isalnum():
        raise HTTPException(status_code=422, detail="Invalid instrument code")
    end_date = end or datetime.now(ZoneInfo("Asia/Taipei")).date()
    start_date = start or (end_date - timedelta(days=92))
    if start_date > end_date or (end_date - start_date).days > 5 * 366:
        raise HTTPException(status_code=422, detail="History range must be within five years (1830 days)")
    sources = ["tdcc:distribution-history", "twse:foreign-holding", "tpex:foreign-holding"] if view == "ownership" else None
    if view not in {"daily", "ownership"}:
        raise HTTPException(status_code=422, detail="view must be daily or ownership")
    result = market_history_db.history(normalized, start_date, end_date, sources=sources)
    # A stock nobody selected before has no stored rows; start its backfill instead of leaving the charts empty.
    collecting = False
    if not result["points"] and normalized.isdigit() and len(normalized) == 4:
        collecting = True
        last = _history_backfill_requested.get(normalized, 0.0)
        if time.monotonic() - last > HISTORY_BACKFILL_COOLDOWN_SECONDS:
            _history_backfill_requested[normalized] = time.monotonic()
            await market_history_collector.enqueue_codes([normalized])
    return {"code": normalized, "view": view, "start": start_date.isoformat(), "end": end_date.isoformat(),
            "collecting": collecting, **result}


HISTORY_BACKFILL_COOLDOWN_SECONDS = 600


def _taiex_closes(start: str) -> dict[str, float]:
    series = market_macro_module._macro_local_cache.get("series:TW_TAIEX") or {}
    return {row["period"]: float(row["value"]) for row in series.get("history") or [] if row["period"] >= start}


class SignalEventBody(BaseModel):
    code: str = Field(pattern=r"^\d{4,6}$")
    publishedAt: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")   # Taipei local time
    direction: str = Field(pattern="^(positive|negative)$")
    title: str = Field(min_length=4, max_length=200)
    sourceUrl: str = Field(pattern=r"^https://", max_length=500)
    reason: str = Field(default="", max_length=500)


@router.post("/signal-events")
async def post_signal_event(body: SignalEventBody, request: Request):
    """A routine records a material Taiwan-stock event once (agent key); re-posting the same event is a no-op."""
    _verify_agent_key(request)
    return market_signal_events_db.record(body.code, body.publishedAt, body.direction, body.title, body.sourceUrl, body.reason)


@router.get("/signal-events", **public_data("重大消息後相對加權指數的逐日追蹤", "行情與標的"))
async def get_signal_events(code: str | None = None, days: int = 60):
    """Events from the last `days` days, each with its post-event run against TAIEX recomputed from stored closes."""
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    since = (today - timedelta(days=min(max(days, 1), 180))).isoformat()
    events = market_signal_events_db.since(since, code.strip().upper() if code else None)
    benchmark = _taiex_closes((today - timedelta(days=200)).isoformat())
    closes: dict[str, dict[str, float]] = {}
    for event in events:
        if event["code"] not in closes:
            history = market_history_db.history(event["code"], today - timedelta(days=200), today,
                                                sources=["twse:daily-price", "tpex:daily-price"])
            closes[event["code"]] = closes_from_history(history["points"])
        event["tracking"] = event_tracking(event["publishedAt"], event["direction"], closes[event["code"]], benchmark)             if benchmark else {"status": "pending", "reason": "TAIEX series not collected yet"}
    return {"since": since, "benchmark": "TAIEX", "events": events}


@router.get("/dashboard/tx-settlements", **public_data("臺股期貨 TX 各月份合約每日結算價", "行情與標的"))
async def get_tx_settlements(month: str | None = None):
    """Per-contract TX settlements (TAIFEX), for comparing a stock future with the same-month TX. Without `month`,
    lists the contract months available."""
    contracts = market_macro_module.tx_contract_settlements()
    if not month:
        return {"months": sorted({m for prices in contracts.values() for m in prices}), "days": len(contracts)}
    if not (len(month) == 6 and month.isdigit()):
        raise HTTPException(status_code=422, detail="month must be YYYYMM")
    return {"month": month, "settlements": [{"date": day, "settlement": prices[month]}
                                            for day, prices in sorted(contracts.items()) if month in prices]}


@router.get("/dashboard/relative/{code}", **public_data("個股相對加權指數的連續跑贏／跑輸", "行情與標的"))
async def get_market_relative_strength(code: str, days: int = 120):
    """Server-computed daily gap to TAIEX, signed streak and cumulative gap (services/relative_strength.py).
    The analysis routines read this instead of fetching TWSE themselves."""
    normalized = code.strip().upper()
    if not (normalized.isdigit() and 4 <= len(normalized) <= 6):
        raise HTTPException(status_code=422, detail="Taiwan stock code required")
    end_date = datetime.now(ZoneInfo("Asia/Taipei")).date()
    start = (end_date - timedelta(days=min(max(days, 10), 400))).isoformat()
    benchmark = _taiex_closes(start)
    if not benchmark:
        return {"code": normalized, "status": "pending", "reason": "TAIEX series not collected yet"}
    history = market_history_db.history(normalized, date.fromisoformat(start), end_date, sources=["twse:daily-price", "tpex:daily-price"])
    return {"code": normalized, **relative_streak(closes_from_history(history["points"]), benchmark)}
_history_backfill_requested: dict[str, float] = {}


@router.get("/dashboard/fundamentals/{code}", **public_data("個股月營收與季度財報（官方資料）", "行情與標的", schema=public_schemas.FUNDAMENTALS, examples=public_schemas.FUNDAMENTALS_EXAMPLES))
async def get_market_fundamentals(code: str):
    """On-demand official TWSE/MOPS current revenue and quarterly statements."""
    try:
        return await market_fundamentals_service.get(code)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Market fundamentals request failed")
        raise HTTPException(status_code=502, detail="Official fundamentals are temporarily unavailable") from exc


@router.put("/dashboard/custom")
async def put_market_dashboard_custom(body: DashboardCustomSelection,
                                      _claims: dict = Depends(require_manage_users_request)):
    seen: set[str] = set()
    normalized = []
    automatic = {item["code"].upper() for item in market_dashboard_db.latest_auto()["positions"]}
    for item in body.symbols:
        code, name, kind = (str(item.get(key, "")).strip() for key in ("code", "name", "productType"))
        key = code.upper()
        if kind not in ("stock", "futures") or not code or not name:
            raise HTTPException(status_code=422, detail="Each selection requires a valid code, name and productType")
        if key not in seen:
            if key in automatic or (kind == "futures" and code.upper() == "TXF"):
                raise HTTPException(status_code=422, detail=f"{code} is already in the fixed or automatic selection")
            search_error = None
            try:
                matches = await shioaji_market_service.search_contracts(code, kind)
            except Exception as exc:
                logger.exception("Unable to validate dashboard custom instrument")
                matches = []
                search_error = exc
            match = next((result for result in matches if result["code"].upper() == code.upper()), None)
            if (not match and kind == "futures" and code.upper().endswith(("R1", "R2"))
                    and matches):
                # Resolve legacy/custom rolling aliases to the current listed
                # month returned by the contract directory.
                match = matches[0]
            if not match:
                # Historical candidates remain selectable after a contract
                # leaves the current directory; live quotes may be absent.
                match = market_dashboard_db.find_candidate(kind, code)
            if not match:
                if search_error:
                    raise HTTPException(status_code=503, detail="Instrument validation is temporarily unavailable") from search_error
                raise HTTPException(status_code=422, detail=f"Unknown {kind} contract: {code}")
            seen.add(key)
            normalized.append({"code": code.upper(), "name": match["name"], "productType": kind,
                               **({"deliveryMonth": match["deliveryMonth"]} if match.get("deliveryMonth") else {})})
    if len(normalized) > 5:
        raise HTTPException(status_code=422, detail="At most five custom instruments are allowed")
    try:
        previous = {(item["code"].upper(), item.get("productType")) for item in market_dashboard_db.custom_symbols()}
        added = [item for item in normalized if (item["code"], item["productType"]) not in previous]
        market_dashboard_db.save_custom_symbols(normalized)
        await market_history_collector.enqueue_codes(
            [item["code"] for item in normalized if item["productType"] == "stock"]
        )
        await market_history_collector.enqueue_futures(
            [item for item in normalized if item["productType"] == "futures"]
        )
    except Exception as exc:
        logger.exception("Failed to save market dashboard settings")
        raise HTTPException(status_code=503, detail="Market dashboard settings unavailable") from exc
    if added:
        start_added_analysis(added)
    return {"symbols": market_dashboard_db.custom_symbols(), "limit": 5, "added": [item["code"] for item in added]}


_added_tasks: set[asyncio.Task] = set()


def start_added_analysis(items: list[dict]) -> None:
    """Fill a new pick's data and start its first AI analysis now, instead of at the next scheduled run."""
    async def run():
        result = await market_automation.analyze_added(market_automation.automation_store(), items, _collect_added)
        logger.info("Added instruments %s: analysis %s", result["codes"], result["state"])

    task = asyncio.create_task(run())
    _added_tasks.add(task)  # keep a reference until it finishes
    task.add_done_callback(_added_tasks.discard)


async def _collect_added(items: list[dict]) -> None:
    stocks = [item["code"] for item in items if item["productType"] == "stock"]
    futures = [item for item in items if item["productType"] == "futures"]
    if stocks:
        market_fundamentals_service.request_history(stocks)  # FinMind statements, queued ahead of the daily pass
        await market_history_collector.collect_codes(stocks)
        from ..services.market_price_targets import price_target_collector
        await price_target_collector.collect_now([{**item, "market": "TW"} for item in items if item["productType"] == "stock"])
    if futures:
        await asyncio.to_thread(market_history_collector.run_futures, futures)


async def _portfolio_with_ibkr() -> dict:
    """Shioaji portfolio with IBKR folded in when enabled and reachable.

    Read policy: Redis cache first (via the Shioaji service); if the cache is
    empty, fall back to the latest Postgres history snapshot. IBKR failures never
    break the base portfolio. A throttled history snapshot is recorded on the way
    out so the DB accrues a time series.
    """
    try:
        portfolio = await shioaji_market_service.get_portfolio()
    except ShioajiCacheUnavailableError:
        snapshot = await asyncio.to_thread(portfolio_history_db.latest_snapshot)
        if snapshot is not None:
            logger.info("Serving portfolio from Postgres history (Redis cache empty)")
            return snapshot
        raise

    try:
        fixed_quote = await shioaji_market_service.get_taiex_futures_quote()
    except Exception:
        fixed_quote = None
        logger.info("Fixed TXF quote unavailable while refreshing public automatic selection")
    if not ibkr_market_service.enabled:
        merged = attach_taiwan_only_regions(portfolio)
    else:
        try:
            ibkr_snapshot = await ibkr_market_service.get_snapshot()
            merged = merge_ibkr_into_portfolio(portfolio, ibkr_snapshot)
        except (IbkrNotConfiguredError, IbkrUnavailableError, IbkrCacheUnavailableError) as exc:
            logger.warning("Skipping IBKR merge: %s", exc)
            merged = attach_taiwan_only_regions(portfolio)
        except Exception:
            logger.exception("Unexpected error merging IBKR portfolio")
            merged = attach_taiwan_only_regions(portfolio)

    # Crypto is its own region; a missing key or failed refresh never breaks the brokerage portfolio.
    try:
        binance_snapshot = await binance_account_service.get_snapshot()
        if binance_snapshot:
            merged = merge_binance_into_portfolio(merged, binance_snapshot)
    except Exception:
        logger.exception("Skipping Binance merge")

    # Entered by hand: the latest Schwab snapshot (USD) joins the overseas region, cash outside the brokers is its own.
    try:
        if portfolio_history_db.is_available():
            from ..services.schwab_account import merge_cash_into_portfolio, merge_schwab_into_portfolio
            schwab = await asyncio.to_thread(portfolio_history_db.broker_snapshots, "schwab", 1)
            merged = merge_schwab_into_portfolio(merged, schwab[0] if schwab else None)
            cash = await asyncio.to_thread(portfolio_history_db.broker_snapshots, "cash", 1)
            merged = merge_cash_into_portfolio(merged, cash[0] if cash else None)
    except Exception:
        logger.exception("Skipping hand-entered accounts")

    try:
        await asyncio.to_thread(portfolio_beta.attach, merged)
    except Exception:
        logger.exception("Portfolio beta unavailable")

    try:
        await asyncio.to_thread(market_dashboard_db.record_portfolio, merged,
                                 fixed_quote.get("symbol") if fixed_quote else None)
    except Exception:
        logger.exception("Failed to update public automatic market selection")

    try:
        # A dashboard read can be the first successful access after the market
        # close. Persist the valid Taiwan source snapshot before returning it,
        # so the following history request can include today's daily point.
        await asyncio.to_thread(portfolio_history_db.record_taiwan, portfolio)
    except Exception:
        logger.exception("Failed to record Taiwan portfolio daily point (non-fatal)")

    try:
        await asyncio.to_thread(portfolio_history_db.record_if_due, merged)
    except Exception:
        logger.exception("Failed to record portfolio history (non-fatal)")
    return merged


@router.get("/auth-status")
async def get_market_auth_status(
    claims: dict = Depends(require_manage_users_request),
):
    return {
        "authenticated": True,
        "subject": claims.get("preferred_username") or claims.get("sub"),
        "roles": claims.get("_roles", []),
        "clientId": claims.get("azp"),
        "audience": claims.get("aud"),
    }


@router.get("/taiex-futures", **public_data("台指期近月報價", "行情與標的"))
async def get_taiex_futures_quote():
    try:
        return await shioaji_market_service.get_taiex_futures_quote()
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except ShioajiCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch TXF quote")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "quote_unavailable",
                "message": "Taiex futures quote is temporarily unavailable",
            },
        ) from exc


@router.get("/mini-tsmc-futures", **public_data("小型台積電期貨報價", "行情與標的"))
async def get_mini_tsmc_futures_quote():
    try:
        return await shioaji_market_service.get_mini_tsmc_futures_quote()
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except ShioajiCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch QFFR1 quote")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "quote_unavailable",
                "message": "Mini TSMC futures quote is temporarily unavailable",
            },
        ) from exc


@router.get("/portfolio")
async def get_portfolio(_claims: dict = Depends(require_palais_reader)):
    if not shioaji_market_service.portfolio_enabled:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "portfolio_disabled",
                "message": "Portfolio dashboard is disabled",
            },
        )
    try:
        return await _portfolio_with_ibkr()
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except ShioajiCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch portfolio")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "portfolio_unavailable",
                "message": "Portfolio data is temporarily unavailable",
            },
        ) from exc


@router.post("/automation/check")
async def check_market_automation(_claims: dict = Depends(require_manage_users_request)):
    """Owner opened the site: report the IBKR session and fire analysis routines that are due."""
    return await market_automation.check(market_automation.automation_store(), market_automation.IbkrSource())


@router.get("/ibkr")
async def get_ibkr_snapshot(_claims: dict = Depends(require_manage_users_request)):
    return await _ibkr_snapshot_or_503()


@router.get("/internal/ibkr")
async def get_ibkr_snapshot_internal(_=Depends(require_internal_secret)):
    return await _ibkr_snapshot_or_503()


async def _ibkr_snapshot_or_503() -> dict:
    try:
        return await ibkr_market_service.get_snapshot()
    except IbkrNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except IbkrUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "gateway_unavailable", "message": str(exc)},
        ) from exc
    except IbkrCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch IBKR snapshot")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "ibkr_unavailable",
                "message": "IBKR data is temporarily unavailable",
            },
        ) from exc


@router.get("/portfolio/history")
async def get_portfolio_history(
    limit: int = 90, _claims: dict = Depends(require_palais_reader)
):
    return await _portfolio_history(limit)


@router.get("/portfolio/returns")
async def get_portfolio_returns(limit: int = 1830, _claims: dict = Depends(require_authenticated)):
    """The founder's return for any signed-in account: percentages, dates and account names, never an amount."""
    answer = await _portfolio_history(limit)
    return {"history": answer["returnHistory"], "basis": answer["returnBasis"]}


@router.get("/broker-accounts/{broker}")
async def get_broker_snapshots(broker: str, limit: int = 60, _claims: dict = Depends(require_palais_reader)):
    from ..databases.portfolio_history_db import BROKERS, portfolio_history_db
    if broker not in BROKERS:
        raise HTTPException(status_code=404, detail="Unknown broker")
    if not portfolio_history_db.is_available():
        raise HTTPException(status_code=503, detail="History database unavailable")
    snapshots = await asyncio.to_thread(portfolio_history_db.broker_snapshots, broker, limit)
    return {"broker": broker, "latest": snapshots[0] if snapshots else None, "snapshots": snapshots}


@router.post("/broker-accounts/{broker}/snapshots", status_code=201)
async def post_broker_snapshot(broker: str, body: dict, _claims: dict = Depends(require_manage_users_request)):
    from ..databases.portfolio_history_db import broker_snapshot_values, portfolio_history_db
    try:
        values = broker_snapshot_values(broker, body, datetime.now(timezone.utc))
    except ValueError as exc:
        raise HTTPException(status_code=404 if str(exc) == "unknown broker" else 422, detail=str(exc)) from None
    if not portfolio_history_db.is_available():
        raise HTTPException(status_code=503, detail="History database unavailable")
    return await asyncio.to_thread(portfolio_history_db.record_broker_snapshot, values)


@router.get("/internal/portfolio/history")
async def get_portfolio_history_internal(limit: int = 90, _=Depends(require_internal_secret)):
    return await _portfolio_history(limit)


async def _portfolio_history(limit: int) -> dict:
    """Daily totals and the return over every account. If one account cannot be read the answer is an error: a return
    over some of the accounts looks right and is wrong."""
    from ..databases.ibkr_research_db import get_ibkr_research_db
    from ..services import account_series
    try:
        rows = await asyncio.to_thread(portfolio_history_db.history, limit)
        accounts, fx = await asyncio.to_thread(lambda: account_series.load(portfolio_history_db, get_ibkr_research_db()))
    except Exception as exc:
        logger.exception("Failed to read portfolio history")
        raise HTTPException(
            status_code=503,
            detail={"code": "history_unavailable", "message": "Portfolio history unavailable"},
        ) from exc
    returns, basis = account_series.combined_return_history(rows, accounts, fx)
    # returnHistory and returnBasis hold percentages, dates and account names only, never an amount.
    return {"count": len(rows), "history": account_series.add_accounts_to_daily_rows(rows, accounts, fx),
            "returnHistory": returns, "returnBasis": basis}


@router.get("/usage")
async def get_market_usage(_claims: dict = Depends(require_manage_users_request)):
    try:
        return await shioaji_market_service.get_usage()
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except ShioajiCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch Shioaji usage")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "usage_unavailable",
                "message": "Shioaji usage is temporarily unavailable",
            },
        ) from exc


@router.get("/internal/usage")
async def get_market_usage_internal(_=Depends(require_internal_secret)):
    try:
        return await shioaji_market_service.get_usage()
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except ShioajiCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch Shioaji usage (internal)")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "usage_unavailable",
                "message": "Shioaji usage is temporarily unavailable",
            },
        ) from exc


@router.get("/internal/portfolio")
async def get_portfolio_internal(_=Depends(require_internal_secret)):
    if not shioaji_market_service.portfolio_enabled:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "portfolio_disabled",
                "message": "Portfolio dashboard is disabled",
            },
        )
    try:
        return await _portfolio_with_ibkr()
    except ShioajiNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "not_configured", "message": str(exc)},
        ) from exc
    except ShioajiCacheUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cache_unavailable", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.exception("Failed to fetch portfolio (internal)")
        raise HTTPException(
            status_code=502,
            detail={
                "code": "portfolio_unavailable",
                "message": "Portfolio data is temporarily unavailable",
            },
        ) from exc

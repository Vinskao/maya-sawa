"""Public card images for Instagram, and owner-only status / manual run for server-side social publishing."""
import asyncio
import os

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from fastapi.responses import Response

from ..core.auth.keycloak import require_manage_users_request
from .market_reports import _verify_agent
from ..databases.market_ai_analysis_db import market_ai_analysis_db
import json

from ..services.social.card import render_card
from ..services.social.diagram import diagram_pages, diagram_title, render_diagram_card
from ..services.social.sources import with_company_name

router = APIRouter(prefix='/market/publishing', tags=['publishing'])


@router.get('/cards/stock/{code}/latest.png', include_in_schema=False)
async def latest_card(code: str):
    """The card behind a shared stock address (/stocks/?stock=): always the current analysis, so it may change."""
    current = (await asyncio.to_thread(market_ai_analysis_db.read, 'stock', code)).get('analysis')
    if not current:
        raise HTTPException(404, 'No such card')
    image = await asyncio.to_thread(lambda: render_card(with_company_name(current)))
    return Response(image, media_type='image/png', headers={'Cache-Control': 'public, max-age=3600'})


@router.get('/cards/{kind}/{code}/{revision}.png', include_in_schema=False)
async def card(kind: str, code: str, revision: int):
    """Only the current revision of a public stock or US macro analysis; Instagram fetches this URL once per post."""
    if kind not in {'stock', 'macro'} or (kind == 'macro' and code != 'US'):
        raise HTTPException(404, 'No such card')
    current = (await asyncio.to_thread(market_ai_analysis_db.read, kind, code)).get('analysis')
    if not current or current['revision'] != revision:
        raise HTTPException(404, 'No such card')
    image = await asyncio.to_thread(lambda: render_card(with_company_name(current)))
    return Response(image, media_type='image/png', headers={'Cache-Control': 'public, max-age=86400'})


@router.get('/comparisons/{group}/{kind}.png', include_in_schema=False)
async def comparison_picture(group: str, kind: str):
    """The picture of one written industry comparison: `post` for the social posts, `preview` for shared links."""
    from ..services.social import comparison_promo
    if kind not in comparison_promo.SIZES:
        raise HTTPException(404, 'No such picture')
    found = await asyncio.to_thread(comparison_promo.read_comparisons)
    item = next((row for row in found if row['id'] == group), None)
    if not item:
        raise HTTPException(404, 'No such comparison')
    image = await asyncio.to_thread(comparison_promo.render, item, kind)
    return Response(image, media_type='image/png', headers={'Cache-Control': 'public, max-age=86400'})


@router.get('/diagrams/{code}/{revision}/{index}.png', include_in_schema=False)
async def diagram(code: str, revision: int, index: int):
    """The index-th Mermaid flowchart of the current public research record, drawn on a card (same size as the summary
    card). Only the current research revision; research records are public (/dashboard/research)."""
    record = (await asyncio.to_thread(market_ai_analysis_db.read, 'research', code)).get('analysis')
    if not record or record['revision'] != revision:
        raise HTTPException(404, 'No such diagram')
    try:
        content = json.loads(record['content'])
    except ValueError:
        raise HTTPException(404, 'No such diagram') from None
    cards = diagram_pages(content)
    if not 0 <= index < len(cards):
        raise HTTPException(404, 'No such diagram')
    path, source, page, _ = cards[index]
    try:
        image = await asyncio.to_thread(render_diagram_card, f"{code} {diagram_title(content, path)}", source, page)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(503, 'Diagram could not be drawn') from exc
    return Response(image, media_type='image/png', headers={'Cache-Control': 'public, max-age=86400'})


def _outbox():
    from ..databases.market_dashboard_db import market_dashboard_db
    from ..services.social.outbox import SocialOutbox
    return SocialOutbox(market_dashboard_db.engine)


@router.get('/social/status', include_in_schema=False)
async def status(user=Depends(require_manage_users_request)):
    from ..services.social import runner
    outbox = await asyncio.to_thread(_outbox)
    page = bool(os.getenv('META_PAGE_ACCESS_TOKEN'))
    configured = {'facebook': page, 'instagram': page, 'threads': bool(os.getenv('THREADS_ACCESS_TOKEN')
                                                                       or outbox.get('threads_token')),
                  'linkedin': bool(os.getenv('LINKEDIN_ACCESS_TOKEN'))}
    from ..services.social.sources import public_sources
    sources = (await asyncio.to_thread(public_sources, None, None))['sources']
    channels = [channel for channel, ready in configured.items() if ready]
    return {'enabled': runner.enabled(), 'configured': configured, 'lastRun': outbox.get(runner.CURSOR),
            'coverage': await asyncio.to_thread(runner.coverage, outbox, sources, channels),
            'posts': await asyncio.to_thread(outbox.posts)}


@router.post('/social/run', include_in_schema=False)
async def run(user=Depends(require_manage_users_request)):
    from ..services.social import runner
    if not runner.enabled():
        raise HTTPException(409, 'Social publishing is disabled (SOCIAL_PUBLISH_ENABLED=false)')
    return await asyncio.to_thread(runner.run_now)


class Candidates(BaseModel):
    candidates: list[dict]


@router.get('/social/reports-wanted', include_in_schema=False)
async def reports_wanted(x_market_agent_key: str | None = Header(None)):
    """Stocks whose analysis is ready to post but that have no research report yet (the report finder's work list)."""
    _verify_agent(x_market_agent_key)
    outbox = await asyncio.to_thread(_outbox)
    return {'wanted': await asyncio.to_thread(outbox.wait_open)}


@router.put('/social/reports-wanted/{code}/candidates', include_in_schema=False)
async def report_candidates(code: str, body: Candidates, x_market_agent_key: str | None = Header(None)):
    """The report finder proposes links for a waiting stock; the owner adds the real report."""
    _verify_agent(x_market_agent_key)
    from datetime import datetime, timezone
    outbox = await asyncio.to_thread(_outbox)
    stored = await asyncio.to_thread(outbox.wait_candidates, code, body.candidates[:10], datetime.now(timezone.utc))
    return {'stored': stored}

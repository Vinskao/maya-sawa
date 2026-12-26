"""The finished 3D share video of a run: stored once by the cloud job or the owner's browser, read by everyone.

Only runs that are public right now are answered, so hiding a run also hides its film.
"""
import asyncio
import os
import re
import time
from functools import lru_cache

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..core.auth.github_actions import verify_workflow
from ..core.auth.keycloak import require_manage_users_request
from ..databases.run_film_db import RunFilmDatabase

MAX_BYTES = 60 * 1024 * 1024   # a film is about 25 to 40 MB
ROUTES_URL = os.getenv("RUN_ROUTES_URL", "http://ty-multiverse-backend/tymb/health-data/routes")
router = APIRouter(prefix="/run-film", tags=["site"])
_known: tuple[float, set[str]] = (0.0, set())


async def film_writer(request: Request) -> None:
    """The owner, or the workflow run-films.yml of the site's own repository."""
    statement = request.headers.get("x-github-statement")
    if not statement:
        await require_manage_users_request(request)
        return
    try:
        await asyncio.to_thread(verify_workflow, statement, audience="tymultiverse-run-film", repository="Vinskao/ty-multiverse",
                                workflow="run-films.yml", ref="refs/heads/dev")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@lru_cache(maxsize=1)
def films() -> RunFilmDatabase:
    from ..databases.market_dashboard_db import market_dashboard_db
    return RunFilmDatabase(market_dashboard_db.engine)


async def routes() -> list[dict]:
    async with httpx.AsyncClient(timeout=5) as client:
        answer = await client.get(ROUTES_URL)
        answer.raise_for_status()
    return answer.json()["data"]


async def public_runs() -> set[str]:
    global _known
    if time.monotonic() - _known[0] > 60 or not _known[1]:
        _known = (time.monotonic(), {str(run["id"]) for run in await routes()})
    return _known[1]


async def _public(run_id: str, lang: str, v: str) -> None:
    if lang not in {"zh", "en"} or not re.fullmatch(r"[\w.-]{1,60}", v) or len(run_id) > 100:
        raise HTTPException(status_code=422, detail="Invalid film")
    try:
        known = await public_runs()
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Runs are unavailable") from exc
    if run_id not in known:
        raise HTTPException(status_code=404, detail="No such run")


@router.head("/{run_id}/{lang}")
async def has_film(run_id: str, lang: str, v: str):
    """Whether the film is there, without reading it: the cloud job asks for every run twice an hour."""
    await _public(run_id, lang, v)
    return Response(status_code=200 if await asyncio.to_thread(films().has, run_id, lang, v) else 404)


@router.get("/{run_id}/{lang}")
async def get_film(run_id: str, lang: str, v: str):
    await _public(run_id, lang, v)
    found = await asyncio.to_thread(films().read, run_id, lang, v)
    if not found:
        raise HTTPException(status_code=404, detail="No film yet")
    return Response(content=found, media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.put("/{run_id}/{lang}")
async def put_film(run_id: str, lang: str, v: str, request: Request, _writer: None = Depends(film_writer)):
    await _public(run_id, lang, v)
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="Film must be 60 MB or smaller")
    if data[4:8] != b"ftyp":
        raise HTTPException(status_code=422, detail="Film must be an MP4")
    return {"updatedAt": await asyncio.to_thread(films().save, run_id, lang, v, bytes(data))}

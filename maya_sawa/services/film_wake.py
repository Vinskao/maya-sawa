"""Starts the cloud film job within minutes of a new run (ty-multiverse-frontend docs/RUN_SHARING.md).

GitHub starts scheduled jobs hours late or not at all, so this looks for public runs without a film and asks for the job.
Off until RUN_FILM_DISPATCH_TOKEN exists: a GitHub token that may only start workflows of the website's repository.
"""
import asyncio
import logging
import os
import time

import httpx

logger = logging.getLogger(__name__)
START_URL = "https://api.github.com/repos/Vinskao/ty-multiverse/actions/workflows/run-films.yml/dispatches"
CHECK_SECONDS = 300
AGAIN_SECONDS = 6 * 3600   # the job works for up to five hours; a film it could not make is tried again after that
FILMED_RUNS = 12           # same as FILMED_RUNS in the website's filmQueue.ts
LANGS = ("zh", "en")


def missing_films(runs: list[dict], stored: set[tuple[str, str]]) -> set[tuple[str, str]]:
    newest = sorted(runs, key=lambda run: str(run.get("day") or ""), reverse=True)[:FILMED_RUNS]
    return {(str(run["id"]), lang) for run in newest for lang in LANGS} - stored


class FilmWake:
    def __init__(self, start, clock=time.monotonic):
        self.start, self.clock = start, clock
        self._asked: set[tuple[str, str]] = set()
        self._at = 0.0

    def check(self, runs: list[dict], stored: set[tuple[str, str]]) -> bool:
        """Asks once for the same missing films, again when a new run joins them or after six hours."""
        missing = missing_films(runs, stored)
        if not missing or (missing <= self._asked and self.clock() - self._at < AGAIN_SECONDS):
            return False
        self.start()
        self._asked, self._at = missing, self.clock()
        return True


def start_job(token: str, http=httpx) -> None:
    answer = http.post(START_URL, json={"ref": "dev"}, timeout=20,
                       headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    if answer.status_code >= 300:
        raise RuntimeError(f"GitHub answered {answer.status_code}")   # never the request: it carries the token


async def loop() -> None:
    token = os.getenv("RUN_FILM_DISPATCH_TOKEN", "").strip()
    if not token:
        return
    from ..api.run_film import films, routes
    wake = FilmWake(lambda: start_job(token))
    await asyncio.sleep(90)
    while True:
        try:
            runs, stored = await routes(), await asyncio.to_thread(films().stored)
            if await asyncio.to_thread(wake.check, runs, stored):
                logger.warning("Run film job started")
        except Exception as exc:
            logger.warning("Run film job not started: %s", exc if isinstance(exc, RuntimeError) else type(exc).__name__)
        await asyncio.sleep(CHECK_SECONDS)

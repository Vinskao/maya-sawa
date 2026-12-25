"""Did every schedule run? One answer for all places (docs/SCHEDULE_BOARD.md). No AI, nothing is started from here."""
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx

from .schedule_log import UNKNOWN
from .schedules import SCHEDULES, TAIPEI, At, Every, Schedule, from_title

logger = logging.getLogger(__name__)
SINCE = datetime(2026, 12, 26, tzinfo=TAIPEI)   # the first full day of the board: a run due before it was never asked to report
GITHUB_SECONDS = 1800
UNKNOWN_DAYS = 45
STATES = ("failed", "late", "ok", "waiting", "off", "unseen")
Times = tuple[datetime | None, datetime | None]     # last success, last failure
_github: dict[str, tuple[float, Times]] = {}


def state(one: Schedule, times: Times, now: datetime) -> str:
    """failed: the last run failed. late: it should have run by now. waiting: its first run on this board is still to come.
    off: this loop has never run here (its account is not connected). unseen: this place does not tell us."""
    ok, failed = times
    if one.reports == "never":
        return "unseen"
    if failed and (ok is None or failed > ok):
        return "failed"
    if one.reports == "output":
        return "ok" if ok else "unseen"
    if ok is None and isinstance(one.when, Every):
        return "off"
    if ok is not None and not one.when.late(ok, now):
        return "ok"
    # A run before the board began may have left nothing: a routine without news sends no notification.
    return "waiting" if isinstance(one.when, At) and one.when.last_due(now - one.when.grace) < SINCE else "late"


def newest(*found: datetime | None) -> datetime | None:
    return max((one for one in found if one), default=None)


def _at(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _submitted(rows: list[dict]) -> datetime | None:
    return newest(*(_at(row["submittedAt"]) for row in rows))


def from_history(rows: list[dict]) -> dict[str, datetime]:
    """Runs told by the notifications that are kept."""
    found: dict[str, datetime] = {}
    for row in rows:
        one = from_title(row["title"])
        if one:
            found[one.id] = newest(found.get(one.id), _at(row["createdAt"]))
    return found


def from_reading(activity: dict) -> dict[str, datetime]:
    """The daily reading: a draft before the backup's hour is ChatGPT's; the backup has nothing to do once a reading is out."""
    found = {"reading-review": activity.get("reviewed"), "reading-fallback": None,
             "reading-draft": newest(*(at for at in activity.get("drafted", ()) if at.astimezone(TAIPEI).strftime("%H:%M") < "10:10"))}
    if activity.get("published"):
        found["reading-fallback"] = datetime.fromisoformat(f"{activity['published']}T10:10:00").replace(tzinfo=TAIPEI)
    return {key: at for key, at in found.items() if at}


def ask_github(repository: str, file: str) -> Times:
    """The newest finished run of a public workflow; needs no sign-in."""
    answer = httpx.get(f"https://api.github.com/repos/{repository}/actions/workflows/{file}/runs",
                       params={"status": "completed", "per_page": 10}, timeout=8, headers={"Accept": "application/vnd.github+json"})
    answer.raise_for_status()
    for run in answer.json().get("workflow_runs", []):
        at = datetime.fromisoformat(run["run_started_at"].replace("Z", "+00:00"))
        if run["conclusion"] == "success":
            return at, None
        if run["conclusion"] in ("failure", "timed_out", "startup_failure"):
            return None, at
    return None, None


def github_times(ask=ask_github, clock=time.monotonic) -> dict[str, Times | None]:
    """None: GitHub could not be asked, which says nothing about the schedule."""
    def one(item: Schedule) -> Times | None:
        kept = _github.get(item.id)
        if kept and clock() - kept[0] < GITHUB_SECONDS:
            return kept[1]
        try:
            found = ask(*item.workflow)
        except Exception as exc:
            logger.warning("GitHub runs of %s unknown: %s", item.id, type(exc).__name__)
            return kept[1] if kept else None
        _github[item.id] = (clock(), found)
        return found
    asked = [item for item in SCHEDULES if item.workflow]
    with ThreadPoolExecutor(5) as pool:
        return dict(zip([item.id for item in asked], pool.map(one, asked)))


def board(now: datetime, runs: dict[str, Times], proofs: dict[str, datetime], github: dict[str, Times | None]) -> dict:
    rows = []
    for one in SCHEDULES:
        ok, failed = runs.get(one.id, (None, None))
        ok = newest(ok, proofs.get(one.id))
        if one.workflow:
            told = github.get(one.id)
            ok, failed = told or (None, None)
            found = state(one, told, now) if told else "unseen"
        else:
            found = state(one, (ok, failed), now)
        zh, en = one.when.words(now)
        last = newest(ok, failed)
        rows.append({"id": one.id, "place": one.place, "name": {"zh": one.name[0], "en": one.name[1]}, "when": {"zh": zh, "en": en},
                     "model": one.model, "state": found, "lastAt": last.astimezone(timezone.utc).isoformat(timespec="seconds") if last else None})
    strangers = [{"name": key.removeprefix(UNKNOWN), "lastAt": times[0].astimezone(timezone.utc).isoformat(timespec="seconds")}
                 for key, times in runs.items() if key.startswith(UNKNOWN) and times[0] and now - times[0] < timedelta(days=UNKNOWN_DAYS)]
    return {"at": now.astimezone(timezone.utc).isoformat(timespec="seconds"), "schedules": rows, "unregistered": strangers,
            "counts": {name: sum(row["state"] == name for row in rows) for name in STATES}}


def read_board(now: datetime | None = None) -> dict:
    """What the database and GitHub know now. A proof found in the notifications is written down, because they are trimmed."""
    from ..databases.ai_visibility_db import ai_visibility_db
    from ..databases.daily_maya_db import get_daily_maya_db
    from ..databases.market_notification_db import market_notification_db
    from ..databases.market_weekly_proposals_db import market_weekly_proposals_db
    from ..databases.schedule_run_db import schedule_run_db
    now = now or datetime.now(timezone.utc)
    database = schedule_run_db()
    runs, proofs = database.all(), {}
    sources = (lambda: from_history(market_notification_db.recent(500)),
               lambda: from_reading(get_daily_maya_db().activity()),
               lambda: {"ai-visibility": _submitted(ai_visibility_db.list(None))},
               lambda: {"opportunity-draft": _submitted(market_weekly_proposals_db.list(None))})
    for source in sources:   # one that cannot be read must not hide the others
        try:
            proofs.update({key: at for key, at in source().items() if at})
        except Exception as exc:
            logger.warning("A proof of runs could not be read: %s", type(exc).__name__)
    for key, at in proofs.items():
        if at > (runs.get(key, (None, None))[0] or datetime.min.replace(tzinfo=timezone.utc)):
            database.record(key, True, at)
    return board(now, runs, proofs, github_times())


def missed(found: dict) -> list[str]:
    """Names for the evening report: what did not run or failed."""
    words = {"failed": "失敗", "late": "沒有按時跑"}
    return [f"{row['name']['zh']}（{words[row['state']]}）" for row in found["schedules"] if row["state"] in words]

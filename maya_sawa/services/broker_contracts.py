"""One download of the broker's contract list a day, however many times the service is deployed.

The Shioaji library keeps the list in ~/.shioaji and downloads all of it (about 37 MB of a 500 MB daily allowance) when
the files are missing, which is every new container. They are copied to the database after a download and put back before
the next login. Only contract files: the login tokens in the same folder are never read or stored.
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..databases.broker_contract_db import broker_contract_db

logger = logging.getLogger(__name__)
FOLDER = Path.home() / ".shioaji"
PATTERN = "contracts-*.parquet"
NEW_LIST_HOUR = 8                 # Taipei: contracts listed today are in a list downloaded after this
SETTLED_SECONDS = 30              # a file younger than this may still be downloading
TAIPEI = timezone(timedelta(hours=8))
_known: dict[str, float] = {}     # files already in the database, by modification time


def list_day_start(now: datetime) -> datetime:
    local = now.astimezone(TAIPEI)
    start = local.replace(hour=NEW_LIST_HOUR, minute=0, second=0, microsecond=0)
    return start if local >= start else start - timedelta(days=1)


def restore(now: datetime | None = None) -> int:
    """Before a login: put back today's list where no file exists. A failure only means the library downloads it."""
    try:
        if any(FOLDER.glob(PATTERN)):
            return 0
        files = broker_contract_db().since(list_day_start(now or datetime.now(timezone.utc)))
        for name, content in files.items():
            if not Path(name).match(PATTERN) or Path(name).name != name:
                continue
            FOLDER.mkdir(parents=True, exist_ok=True)
            path = FOLDER / name
            path.write_bytes(content)
            _known[name] = path.stat().st_mtime
        return len(files)
    except Exception:
        logger.warning("Broker contract list not restored; the library downloads it", exc_info=True)
        return 0


def keep() -> int:
    """After a login: copy files the library has just downloaded. Looks at file times only when there is nothing new."""
    saved = 0
    try:
        for path in FOLDER.glob(PATTERN):
            changed = path.stat().st_mtime
            if _known.get(path.name) == changed or time.time() - changed < SETTLED_SECONDS:
                continue
            broker_contract_db().save(path.name, datetime.fromtimestamp(changed, timezone.utc), path.read_bytes())
            _known[path.name] = changed
            saved += 1
    except Exception:
        logger.warning("Broker contract list not kept; the next container downloads it again", exc_info=True)
    return saved

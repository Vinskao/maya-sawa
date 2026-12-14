"""Chat wording and settings edited in the sheet (tab chatConfig), layered over core/data/*.json.

Keys are `file.path`, e.g. rules.POWER_RULES or constants.LLM_CONFIG.TEMPERATURE. A blank or missing key keeps the
file's value. A value that would break the chat (unknown key, new {placeholder}, not a number) is rejected.
"""
import json
import logging
import re
import time
from pathlib import Path
from string import Formatter

logger = logging.getLogger(__name__)
DATA = Path(__file__).parents[1] / "data"
CACHE_SECONDS = 60
EDITABLE = ("rules.", "prompts.GLOBAL_RULES.", "prompts.NOT_FOUND_PROMPT.", "prompts.CHAT_PROMPT_TEMPLATE",
            "prompts.TRANSLATION_PROMPT", "constants.GENDER_MAPPING.", "constants.POWER_COMPARISON_MAPPING.",
            "constants.LLM_CONFIG.TEMPERATURE", "constants.LLM_CONFIG.MAX_TOKENS", "messages.", "settings.")
# settings.* have no JSON default: they override environment values (core/services/qa_daily_quota.py).
SETTINGS = {"settings.DAILY_LIMIT_STANDARD": 0, "settings.DAILY_LIMIT_PRIVILEGED": 0}
_cache: dict = {"at": 0.0, "values": {}}
_db = None


def _database():
    global _db
    if _db is None:
        from ...databases.chat_config_db import ChatConfigDatabase
        from ...databases.market_dashboard_db import market_dashboard_db
        _db = ChatConfigDatabase(market_dashboard_db.engine)
    return _db


def _file(name: str) -> dict:
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def defaults() -> dict[str, object]:
    """Every editable key with its value from the files."""
    flat = dict(SETTINGS)

    def walk(prefix, node):
        for key, value in node.items():
            if isinstance(value, dict):
                walk(f"{prefix}{key}.", value)
            else:
                flat[prefix + key] = value

    for name in ("rules", "prompts", "constants", "messages"):
        walk(f"{name}.", _file(name))
    return {key: value for key, value in flat.items() if key.startswith(EDITABLE)}


def _fields(text: str) -> set[str]:
    try:
        return {field for _, field, _, _ in Formatter().parse(text) if field is not None}
    except ValueError:
        return set(re.findall(r"[{}]", text))


def _typed(default, text: str):
    if isinstance(default, str):
        if not _fields(text) <= _fields(default):
            raise ValueError(f"unknown placeholder; allowed: {sorted(_fields(default))}")
        return text
    number = float(text)
    return number if isinstance(default, float) else int(number)


def save(items: dict[str, str]) -> dict:
    known, accepted, rejected = defaults(), {}, []
    for key, text in items.items():
        text = str(text).strip()
        if not text:
            continue
        try:
            if key not in known:
                raise ValueError("unknown key")
            _typed(known[key], text)
        except ValueError as exc:
            rejected.append(f"{key}: {exc}")
            continue
        accepted[key] = text
    _database().replace(accepted)
    refresh()
    return {"saved": len(accepted), "rejected": rejected}


def refresh() -> None:
    _cache["at"] = 0.0


def overrides() -> dict[str, object]:
    if time.monotonic() - _cache["at"] > CACHE_SECONDS or not _cache["at"]:
        try:
            known = defaults()
            _cache["values"] = {key: _typed(known[key], text) for key, text in _database().read().items() if key in known}
        except Exception:
            logger.warning("Chat settings unavailable; using the files", exc_info=True)
        _cache["at"] = time.monotonic()
    return _cache["values"]


def apply(name: str, data: dict) -> dict:
    """A copy of the file's content with the sheet's values for `name.` keys on top."""
    merged = json.loads(json.dumps(data))
    for key, value in overrides().items():
        head, *path = key.split(".")
        if head != name:
            continue
        node = merged
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value
    return merged


def message(key: str) -> str:
    return overrides().get(f"messages.{key}") or _file("messages")[key]


def setting(key: str, default: int) -> int:
    return overrides().get(f"settings.{key}", default)


def current() -> list[dict[str, str]]:
    """What the chat uses now, for filling the sheet. settings.* stay blank while the environment decides them."""
    values = {**defaults(), **overrides()}
    return [{"key": key, "value": "" if key in SETTINGS and key not in overrides() else str(value)}
            for key, value in values.items()]

"""Rules for the researchers' experience: a lesson names a real piece of work of that researcher, in both languages.

A count of lessons per skill is all the site calls "development". There is no score: nothing here could measure one.
"""
from datetime import date
from functools import lru_cache
import json
from pathlib import Path
import re

from .analysis_researcher import owner_of
from .daily_maya_cast import cast_ids, cast_turns, owners_apply
from .market_presenters import ANALYSIS_OWNERS_FROM, CONTENT_OWNERS_FROM, PRESENTERS, SPEAKERS

RESEARCHERS = SPEAKERS  # the assistants learn from the readings they speak in; analyses stay with their researcher
PER_DAY = 3
LIMITS = {("subject", "zh"): (1, 40), ("subject", "en"): (1, 60), ("title", "zh"): (6, 40), ("title", "en"): (6, 110), ("lesson", "zh"): (20, 200), ("lesson", "en"): (20, 480)}
# Owner, 2026-12-25: a researcher is called by name, never by a pronoun. 其他 and 吉他 are other words.
PRONOUN = re.compile(r"她|(?<![其吉])他(?!人)|\b(?:she|her|hers|herself|he|him|his|himself)\b", re.IGNORECASE)
_WORK = re.compile(r"([a-z-]+):([A-Z0-9-]{1,48}):(\d{1,6})")
_READING = re.compile(r"daily:(\d{4}-\d{2}-\d{2})")
_SEEDS = Path(__file__).resolve().parents[2] / "config" / "researcher-experience.json"


@lru_cache(maxsize=1)
def seeds() -> list[dict]:
    """What the three had already covered in published readings before this table existed; each line was checked against its text."""
    return [{**row, "day": row["source"].removeprefix("daily:")} for row in json.loads(_SEEDS.read_text(encoding="utf-8"))]


def _spoke(readings, day: str) -> list[str]:
    for row in readings.published(day=day):
        if owners_apply(date.fromisoformat(day)):
            return cast_ids(cast_turns(row["content"], row.get("speakers")))
    return []


def problem(researcher: str, row: dict, analyses, readings) -> str | None:
    """Why this lesson cannot be stored, or None."""
    skills = [skill["id"] for skill in PRESENTERS[researcher]["skills"]]
    if row["skill"] not in skills:
        return f"skill 要是 {'、'.join(skills)} 其中之一"
    for (part, language), (least, most) in LIMITS.items():
        text = row[part].get(language, "").strip()
        if not least <= len(text) <= most:
            return f"{part}.{language} 要 {least} 到 {most} 個字，現在是 {len(text)}"
        if PRONOUN.search(text):
            return f"{part}.{language} 不要用代名詞（她、他、she、her），直接寫名字或公司"
    reading, work = _READING.fullmatch(row["source"]), _WORK.fullmatch(row["source"])
    if reading:
        return None if researcher in _spoke(readings, reading[1]) else f"{PRESENTERS[researcher]['name']} 沒有在這一天已核准的精讀裡出場"
    if not work:
        return "source 要寫成 種類:代碼:版本（例：stock:3081:12）或 daily:YYYY-MM-DD"
    kind, code, revision = work[1], work[2], int(work[3])
    if owner_of(kind, code) != researcher:
        return f"{kind}:{code} 不是 {PRESENTERS[researcher]['name']} 負責的分析"
    return None if analyses.exists(kind, code, revision) else "找不到這個版本的分析"


def overview(experience, analyses, readings) -> list[dict]:
    learned = experience.per_skill()
    done = {who: [0, set()] for who in RESEARCHERS}
    for kind, code, count in analyses.work(ANALYSIS_OWNERS_FROM):
        who = owner_of(kind, code)
        if who:
            done[who][0] += count
            done[who][1].add(code)
    spoken = dict.fromkeys(RESEARCHERS, 0)
    for row in readings.published(limit=400):
        if row["day"] >= CONTENT_OWNERS_FROM.isoformat():
            for who in cast_ids(cast_turns(row["content"], row.get("speakers"))):
                spoken[who] += 1
    return [{
        "id": who, "name": PRESENTERS[who]["name"], "role": PRESENTERS[who]["role"],
        "skills": [{**skill, "count": learned.get((who, skill["id"]), (0, None))[0],
                    "latest": learned.get((who, skill["id"]), (0, None))[1]} for skill in PRESENTERS[who]["skills"]],
        "work": {"analyses": done[who][0], "subjects": len(done[who][1]), "readings": spoken[who]},
        "experience": experience.recent(who, limit=30),
    } for who in RESEARCHERS]

"""The three researchers: skills, work and experience. Reading is public; only the owner or the scheduled routine writes."""
import asyncio
from datetime import datetime, timezone
import logging
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..core.public_api import public_data
from ..databases.researcher_experience_db import AlreadyRecorded
from ..services import researcher_experience as rules

logger = logging.getLogger(__name__)
KEEP_SECONDS = 600


class Both(BaseModel):
    zh: str = Field(max_length=500)
    en: str = Field(max_length=500)


class Lesson(BaseModel):
    skill: str = Field(max_length=40)
    subject: str = Field(min_length=1, max_length=60)
    source: str = Field(max_length=80)
    title: Both
    lesson: Both


def make_router(experience, analyses, readings, editor, now=lambda: datetime.now(timezone.utc)):
    router = APIRouter(prefix="/market/researchers", tags=["researchers"])
    kept: dict = {}  # the last overview; it reads every published script, so not on every visit

    def known(researcher: str) -> str:
        if researcher not in rules.RESEARCHERS:
            raise HTTPException(404, "Unknown researcher")
        return researcher

    @router.get("", **public_data("三位研究員的技能、工作量與經驗", "AI 分析與研究"))
    async def researchers():
        if kept and (now() - kept["at"]).total_seconds() < KEEP_SECONDS:
            return kept["reply"]
        try:
            kept.update(reply={"researchers": await asyncio.to_thread(rules.overview, experience, analyses, readings)}, at=now())
            return kept["reply"]
        except Exception as exc:
            logger.exception("Researchers unavailable")
            raise HTTPException(503, "Researchers unavailable") from exc

    @router.get("/{researcher}/experience")
    async def past(researcher: str, skill: str | None = None, limit: int = 20):
        rows = await asyncio.to_thread(experience.recent, known(researcher), skill, max(1, min(limit, 100)))
        return {"researcher": researcher, "experience": rows}

    @router.post("/{researcher}/experience")
    async def record(researcher: str, body: Lesson, who: str = Depends(editor)):
        row = {**body.model_dump(), "researcher": known(researcher),
               "day": now().astimezone(ZoneInfo("Asia/Taipei")).date().isoformat()}
        trouble = await asyncio.to_thread(rules.problem, researcher, row, analyses, readings)
        if trouble:
            raise HTTPException(422, trouble)
        if await asyncio.to_thread(experience.written_on, researcher, row["day"]) >= rules.PER_DAY:
            raise HTTPException(429, f"今天已經記了 {rules.PER_DAY} 筆，只留最重要的")
        try:
            key = await asyncio.to_thread(experience.add, row, who)
            kept.clear()
            return {"saved": True, "id": key}
        except AlreadyRecorded as exc:
            raise HTTPException(409, "這份內容的這項技能已經記過") from exc

    return router

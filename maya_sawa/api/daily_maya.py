"""Isolated, bounded GPT drafts and keyed reviewer actions."""
import asyncio
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator

from ..services.daily_maya_cast import cast_ids, cast_turns, check_speakers, owners_apply, skill_problem, team_problem
from ..services.daily_maya_editorial import holding_disclosures, number_recitals
from ..services.daily_maya_glossary import explain_message, missing_explanations
from ..services.daily_maya_reading import FAREWELL, InvalidReading, validate_reading
from ..services.daily_maya_sources import _REFERENCE, validate_sources
from ..services.daily_maya_speech import InvalidSpokenTranscript, validate_spoken_transcript

GUIDE = Path(__file__).resolve().parents[2] / 'routines' / 'guides' / 'daily-reading.md'
ANALYSIS_URL = 'https://tymultiverse.cc/maya-sawa/market/dashboard/analysis/{code}?productType={productType}'
# Plain one-line text only: no line breaks, Markdown markers or HTML brackets.
_TITLE_FORBIDDEN = re.compile(r'[\r\n#*`\[\]<>]')


def default_title(day):
    """Dated fallback so an episode is never untitled while older prompts still omit the title."""
    return '每日市場精讀｜' + day.replace('-', '/')


class Submission(BaseModel):
    day: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    title: str | None = Field(default=None, max_length=200)
    content: str = Field(min_length=1, max_length=20000)
    # Same piece laid out for readers (paragraphs, `## ` headings, ordinary punctuation); never sent to speech.
    reading: str | None = Field(default=None, max_length=20000)
    sources: list[str] = Field(min_length=1, max_length=50)
    # Speaker per content paragraph: maya, chin, uiobbeci, and from 2026-12-29 (then required) kagura, shuan, yui, doire.
    speakers: list[str] | None = Field(default=None, max_length=200)

    @field_validator('title')
    @classmethod
    def plain_short_title(cls, value):
        if value is None:
            return None
        value = value.strip()
        if not value or len(value) > 120 or _TITLE_FORBIDDEN.search(value):
            raise ValueError('Title must be 1-120 plain-text characters on one line')
        return value


class Review(BaseModel):
    decision: str = Field(pattern=r'^(approved|rejected)$')
    note: str = Field(min_length=1, max_length=1000)


def make_router(db, analyses, authorized, clock=lambda: datetime.now(timezone.utc), on_approved=None, conference_check=None, coverage_check=None, changes=None, numbers=None, events=None):
    router = APIRouter(prefix='/market/daily-maya', tags=['daily maya'])

    async def or_empty(read, what):
        """What the writer's list adds to an analysis; the list itself never fails because of it."""
        try:
            return await read() if read is not None else None
        except Exception:
            import logging
            logging.getLogger(__name__).warning('%s for the daily draft unavailable', what, exc_info=True)
            return None

    async def invented_conferences(content, day):
        """Company names the text gives a conference to that the event list does not have; [] when the list cannot be read."""
        if conference_check is None:
            return []
        try:
            return await conference_check(content, day)
        except Exception:
            import logging
            logging.getLogger(__name__).warning('Conference check unavailable; the reviewer has to verify events by hand', exc_info=True)
            return []

    def require_agent(request):
        if not authorized(request):
            raise HTTPException(401, 'Invalid agent key')

    @router.get('/guide', response_class=PlainTextResponse)
    async def guide():
        """The writing rules shared by every writer and the reviewer. The ChatGPT task has no repository to read them from."""
        return PlainTextResponse(GUIDE.read_text(encoding='utf-8'))

    @router.get('/presenter')
    async def presenter(day: str | None = None):
        """Today's reader and speech style, so the AI writer puts her own interjections into content (2026-12-08)."""
        from datetime import date as _date
        from ..services.market_presenters import presenter_style
        try:
            target = _date.fromisoformat(day) if day else clock().astimezone(ZoneInfo('Asia/Taipei')).date()
        except ValueError as exc:
            raise HTTPException(422, 'day must be YYYY-MM-DD') from exc
        return presenter_style(target)

    @router.get('/updates')
    async def updates():
        """Analyses the homepage gained since the last episode, so the writer builds on them."""
        if changes is None:
            raise HTTPException(503, 'Update list unavailable')
        now = clock()
        today = now.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
        previous = next((row for row in await asyncio.to_thread(db.published) if row['day'] < today), None)
        since = now - timedelta(days=1)
        if previous and previous['reviewedAt']:
            since = datetime.fromisoformat(previous['reviewedAt'])
            since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
        latest = {}
        for row in await asyncio.to_thread(changes, since, now):
            key = (row['productType'], row['code'])
            if key not in latest or row['revision'] > latest[key]['revision']:
                latest[key] = row
        # Macro and outlook set the frame of an episode, so they come first.
        order = {'macro': 0, 'outlook': 1}
        # Each stock comes with its figures and its news: the writer reads without a key, and the full lists need one.
        figures = await or_empty(numbers, 'Figures') or {}
        news = {}
        for event in await or_empty(events, 'Company news') or []:
            market = (event.get('market') or 'TW').upper()
            code = event['code'] if market == 'TW' else f"{event['code']}-{market}"
            news.setdefault(code, []).append({k: v for k, v in event.items() if k not in ('code', 'name', 'market')})
        # A company with news is listed even when its analysis did not change: a draft that skips it is refused.
        for code in news:
            if code in figures and ('stock', code) not in latest:
                row = (await asyncio.to_thread(analyses.read, 'stock', code))['analysis']
                if row:
                    latest[('stock', code)] = row
        items = []
        for row in sorted(latest.values(), key=lambda r: (order.get(r['productType'], 2), r['productType'], r['code'])):
            ref = f"{row['productType']}:{row['code']}:{row['revision']}"
            facts = (('numbers', figures), ('events', news)) if row['productType'] == 'stock' else ()
            items.append({'productType': row['productType'], 'code': row['code'], 'revision': row['revision'],
                          'updatedAt': row['updatedAt'], 'excerpt': row['content'][:300],
                          'source': ref if _REFERENCE.fullmatch(ref) else ANALYSIS_URL.format(**row),
                          **{key: found[row['code']] for key, found in facts if row['code'] in found}})
        # What was said last time, so the writer follows up on it instead of repeating it.
        last = previous and {key: previous[key] for key in ('day', 'title', 'content')}
        return {'since': since.isoformat(), 'previous': last, 'updates': items}

    @router.post('/proposals')
    async def submit(body: Submission):
        now = clock()
        if body.day != now.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat():
            raise HTTPException(422, 'Day must be today in Asia/Taipei')
        # A scheduled writer has one run to get it right, so every problem is reported at once, each with its fix.
        problems = []
        # Same check the audio worker applies: refuse now with the reason, instead of failing silently after approval.
        try:
            validate_spoken_transcript(body.content)
        except InvalidSpokenTranscript as exc:
            problems.append(f'content 無法朗讀（{exc}）：只能用中文逗號與句號，不得有 Markdown、條列、'
                            '其他標點或來源、版本、資料截點等製程用語，請改寫後重新提交')
        if body.speakers:
            problems.append(check_speakers(body.content, body.speakers))
        problems.append(team_problem(date.fromisoformat(body.day), body.speakers))
        problems.append(skill_problem(date.fromisoformat(body.day), body.content, body.speakers))
        # Listeners must understand the terms: first mention of an indicator needs a plain sentence saying what it is (2026-11-16).
        unexplained = missing_explanations(body.content)
        if unexplained:
            problems.append(explain_message(unexplained))
        problems += number_recitals(body.content)
        problems += holding_disclosures(body.content + '\n' + (body.reading or '') + '\n' + (body.title or ''))
        invented = await invented_conferences(body.content, body.day)
        if invented:
            from ..services.daily_maya_events import message
            problems.append(message(invented))
        # Held stocks with a highlighted event must be in the text (2026-11-19); an unreadable list never blocks a draft.
        if coverage_check is not None:
            try:
                skipped = await coverage_check(body.content, body.day)
            except Exception:
                import logging
                logging.getLogger(__name__).warning('Coverage check unavailable', exc_info=True)
                skipped = []
            if skipped:
                from ..services.daily_maya_coverage import message as coverage_message
                problems.append(coverage_message(skipped))
        # Most rejected drafts stopped at a stock's next checkpoint; refuse them here so the writer fixes it in the same run.
        if not body.content.strip().endswith(FAREWELL) or (body.reading is not None and not body.reading.strip().endswith(FAREWELL)):
            problems.append(f'缺整集結語：content 與 reading 最後都要有獨立結語段，用兩到三句收束總經與個股的判斷、'
                            f'限制與後續觀察（不加新事實），最後一句必須是「{FAREWELL}」')
        reading = None
        if body.reading is not None:
            try:
                reading = validate_reading(body.reading)
            except InvalidReading as exc:
                problems.append(f'reading 不適合閱讀（{exc}），請改寫後重新提交；content 維持朗讀稿格式')
        try:
            await asyncio.to_thread(validate_sources, body.sources, analyses)
        except ValueError as exc:
            problems.append(str(exc))
        problems = [problem for problem in problems if problem]
        if problems:
            raise HTTPException(422, '\n'.join(problems))
        try:
            row, created = await asyncio.to_thread(db.submit, body.day, body.content, body.sources, now,
                                                   title=body.title or default_title(body.day), reading=reading,
                                                   speakers=body.speakers or None)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OverflowError as exc:
            raise HTTPException(429, str(exc)) from exc
        return {'id': row['id'], 'created': created, 'status': row['status']}

    @router.get('/proposals')
    async def pending(request: Request, status: str = 'pending', day: str | None = None):
        """Pending drafts by default. `status=rejected&day=YYYY-MM-DD` lists that day's rejected drafts with their review
        notes, so the fallback writer can keep the parts of the GPT draft that were fine instead of starting over.
        `status=approved` is the only place with the note of a published reading: it names the shares held."""
        require_agent(request)
        if status == 'pending':
            return {'proposals': await asyncio.to_thread(db.pending)}
        if status not in ('rejected', 'approved'):
            raise HTTPException(422, 'status must be pending, rejected or approved')
        try:
            datetime.strptime(day or '', '%Y-%m-%d')
        except ValueError as exc:
            raise HTTPException(422, 'day (YYYY-MM-DD) is required for rejected and approved drafts') from exc
        return {'proposals': await asyncio.to_thread(db.by_status, status, day)}

    @router.post('/proposals/{proposal_id}/review')
    async def review(proposal_id: str, body: Review, request: Request):
        require_agent(request)
        row = await asyncio.to_thread(db.get, proposal_id)
        if not row:
            raise HTTPException(404, 'Proposal not found')
        if row['status'] != 'pending':
            raise HTTPException(409, 'Proposal already reviewed')
        if body.decision == 'approved':
            try:
                await asyncio.to_thread(validate_sources, row['sources'], analyses)
            except ValueError as exc:
                raise HTTPException(409, 'Source revision no longer available') from exc
            invented = await invented_conferences(row['content'], row['day'])
            if invented:
                from ..services.daily_maya_events import message
                raise HTTPException(409, '不能核准：' + message(invented))
        try:
            changed = await asyncio.to_thread(db.review, proposal_id, body.decision, body.note, clock())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not changed:
            raise HTTPException(409, 'Proposal already reviewed')
        if body.decision == 'approved' and on_approved:
            published_row = await asyncio.to_thread(db.get, proposal_id)
            try:
                await asyncio.to_thread(on_approved, published_row)
            except Exception:
                # Publication remains committed; queue reconciliation can repair a missed audio job.
                import logging
                logging.getLogger(__name__).exception('Daily Maya audio job enqueue failed')
        return {'id': proposal_id, 'status': body.decision}

    @router.get('')
    async def published():
        items = await asyncio.to_thread(db.published)
        for item in items:  # who is in the episode; older days keep their weekday presenter (None)
            item.pop('reviewNote', None)   # for the reviewers only: it says which shares are held
            by_content = owners_apply(datetime.strptime(item['day'], '%Y-%m-%d').date())
            item['cast'] = cast_ids(cast_turns(item['content'], item.get('speakers'))) if by_content else None
        return {'items': items}

    return router

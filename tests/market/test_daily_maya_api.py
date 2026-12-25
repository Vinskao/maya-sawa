from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api.daily_maya import make_router
from maya_sawa.databases.daily_maya_db import DailyMayaDatabase


class Analysis:
    def read(self, kind, code):
        return {'history': [{'revision': 2}] if (kind, code) == ('stock', '2330') else []}


def test_submit_review_authorization_and_source_revalidation():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    db = DailyMayaDatabase(engine)
    analysis = Analysis()
    app = FastAPI()
    app.include_router(make_router(db, analysis, lambda request: request.headers.get('x-market-agent-key') == 'test',
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc)))
    client = TestClient(app)
    body = {'day': '2026-11-03', 'content': '財報支持這個看法。今天的市場精讀到這裡，我們下次見。', 'sources': ['stock:2330:2']}
    assert client.post('/market/daily-maya/proposals', json={**body, 'sources': ['stock:2330:3']}).status_code == 422
    row = client.post('/market/daily-maya/proposals', json=body).json()
    assert row['created'] and client.get('/market/daily-maya').json()['items'] == []
    assert client.get('/market/daily-maya/proposals').status_code == 401
    headers = {'x-market-agent-key': 'test'}
    assert len(client.get('/market/daily-maya/proposals', headers=headers).json()['proposals']) == 1
    assert client.post('/market/daily-maya/proposals/' + row['id'] + '/review', json={'decision': 'approved', 'note': 'verified'}).status_code == 401
    analysis.read = lambda *args: {'history': []}
    assert client.post('/market/daily-maya/proposals/' + row['id'] + '/review', headers=headers, json={'decision': 'approved', 'note': 'verified'}).status_code == 409
    assert client.get('/market/daily-maya').json()['items'] == []


def test_unspeakable_content_is_refused_at_submission_with_the_reason():
    """2026-11-10: a draft that the speech check would reject must fail at POST, not silently after approval."""
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(make_router(DailyMayaDatabase(engine), Analysis(), lambda request: False,
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc)))
    client = TestClient(app)
    for content, wrong in [('需求改善；但成本上升。', '；'), ('根據報告，需求穩健。', '根據報告'), ('**需求改善**：獲利下降。', '：')]:
        response = client.post('/market/daily-maya/proposals',
                               json={'day': '2026-11-03', 'content': content, 'sources': ['stock:2330:2']})
        assert response.status_code == 422, content
        assert 'content' in response.json()['detail'] and '朗讀' in response.json()['detail']
        assert wrong in response.json()['detail']  # the writer is told which words or marks to remove
    ok = client.post('/market/daily-maya/proposals',
                     json={'day': '2026-11-03', 'content': '需求改善，獲利率卻下降。今天的市場精讀到這裡，我們下次見。', 'sources': ['stock:2330:2']})
    assert ok.status_code == 200 and ok.json()['created']


def test_approval_publishes_once_and_identical_retry_is_idempotent():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    db = DailyMayaDatabase(engine)
    queued = []
    app = FastAPI()
    app.include_router(make_router(db, Analysis(), lambda request: request.headers.get('x-market-agent-key') == 'test',
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc),
                                   on_approved=lambda row: queued.append(row)))
    client = TestClient(app)
    body = {'day': '2026-11-03', 'content': '證據與影響。今天的市場精讀到這裡，我們下次見。', 'sources': ['stock:2330:2']}
    first = client.post('/market/daily-maya/proposals', json=body).json()
    again = client.post('/market/daily-maya/proposals', json=body).json()
    assert first['id'] == again['id'] and not again['created']
    headers = {'x-market-agent-key': 'test'}
    path = '/market/daily-maya/proposals/' + first['id'] + '/review'
    assert client.post(path, headers=headers, json={'decision': 'approved', 'note': 'verified'}).status_code == 200
    assert client.post(path, headers=headers, json={'decision': 'approved', 'note': 'verified'}).status_code == 409
    assert client.get('/market/daily-maya').json()['items'][0]['id'] == first['id']
    assert len(queued) == 1 and queued[0]['content'] == body['content']


def test_draft_without_the_closing_farewell_is_refused_at_submission():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(make_router(DailyMayaDatabase(engine), Analysis(), lambda request: False,
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc)))
    client = TestClient(app)
    response = client.post('/market/daily-maya/proposals', json={
        'day': '2026-11-03', 'content': '大立光的下一個驗證點是十一月營收。', 'sources': ['stock:2330:2']})
    assert response.status_code == 422 and '結語' in response.json()['detail']


def test_the_agent_can_list_todays_rejected_drafts_but_nobody_else_can():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    db = DailyMayaDatabase(engine)
    app = FastAPI()
    app.include_router(make_router(db, Analysis(), lambda request: request.headers.get('x-market-agent-key') == 'test',
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc)))
    client = TestClient(app)
    headers = {'x-market-agent-key': 'test'}
    body = {'day': '2026-11-03', 'content': '財報支持這個看法。今天的市場精讀到這裡，我們下次見。', 'sources': ['stock:2330:2']}
    row = client.post('/market/daily-maya/proposals', json=body).json()
    assert client.post('/market/daily-maya/proposals/' + row['id'] + '/review', headers=headers,
                       json={'decision': 'rejected', 'note': '第二段數字過期'}).status_code == 200
    assert client.get('/market/daily-maya/proposals?status=rejected&day=2026-11-03').status_code == 401
    listed = client.get('/market/daily-maya/proposals?status=rejected&day=2026-11-03', headers=headers).json()['proposals']
    assert [p['reviewNote'] for p in listed] == ['第二段數字過期'] and listed[0]['content'].startswith('財報支持')
    assert client.get('/market/daily-maya/proposals', headers=headers).json()['proposals'] == []   # default is still pending only
    assert client.get('/market/daily-maya/proposals?status=approved', headers=headers).status_code == 422
    assert client.get('/market/daily-maya/proposals?status=rejected&day=nope', headers=headers).status_code == 422


def test_the_reviewers_note_is_only_for_the_reviewers():
    """Until 2026-12-25 the public list carried the note, and 20 of 48 notes named the shares the owner holds."""
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(make_router(DailyMayaDatabase(engine), Analysis(), lambda request: request.headers.get('x-market-agent-key') == 'test',
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc)))
    client, headers = TestClient(app), {'x-market-agent-key': 'test'}
    body = {'day': '2026-11-03', 'content': '財報支持這個看法。今天的市場精讀到這裡，我們下次見。', 'sources': ['stock:2330:2']}
    row = client.post('/market/daily-maya/proposals', json=body).json()
    client.post('/market/daily-maya/proposals/' + row['id'] + '/review', headers=headers, json={'decision': 'approved', 'note': '持股逐筆核對過'})
    public = client.get('/market/daily-maya')
    assert len(public.json()['items']) == 1 and 'reviewNote' not in public.json()['items'][0] and '持股' not in public.text
    address = '/market/daily-maya/proposals?status=approved&day=2026-11-03'
    assert client.get(address).status_code == 401
    assert [p['reviewNote'] for p in client.get(address, headers=headers).json()['proposals']] == ['持股逐筆核對過']


def test_a_refused_draft_is_told_every_problem_at_once():
    """2026-12-25: one reason per attempt meant five or six rounds; the writer of a scheduled run has one chance."""
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(make_router(DailyMayaDatabase(engine), Analysis(), lambda request: False,
                                   lambda: datetime(2026, 11, 3, 2, tzinfo=timezone.utc)))
    recital = '營收年增百分之一點五九，季增二點三四，毛利率三點五六，存貨天數四點七八，壓力來自折現率。'
    response = TestClient(app).post('/market/daily-maya/proposals', json={
        'day': '2026-11-03', 'content': recital, 'reading': '一段。\n\n兩段。\n\n三段。',
        'speakers': ['uiobbeci', 'maya'], 'sources': ['futures:TXF:3']})
    detail = response.json()['detail']
    assert response.status_code == 422
    for reason in ('speakers', '折現率', '第 1 段', '結語', '## 總經', 'futures:TXF:3'):
        assert reason in detail, reason


def test_the_writing_rules_are_served_so_a_writer_outside_the_repository_always_reads_the_current_ones():
    """2026-12-25: the ChatGPT prompt is pasted by hand, stayed at an old version, and every draft since 11-12 was rejected."""
    root = Path(__file__).resolve().parents[2]
    app = FastAPI()
    app.include_router(make_router(None, None, lambda request: False))
    guide = TestClient(app).get('/market/daily-maya/guide')
    assert guide.status_code == 200 and guide.headers['content-type'] == 'text/plain; charset=utf-8'
    assert guide.text == (root / 'routines/guides/daily-reading.md').read_text(encoding='utf-8')
    # The image is built from the repository; an ignore rule that drops the file would only show up as a 500 in production.
    ignored = [line.strip().rstrip('/') for line in (root / '.dockerignore').read_text(encoding='utf-8').splitlines()]
    assert not {'routines', 'routines/guides', '**/*.md', '**/guides'} & set(ignored)

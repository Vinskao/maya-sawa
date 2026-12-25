"""The writer is told what the homepage gained since the last episode (2026-12-14)."""
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api.daily_maya import make_router
from maya_sawa.databases.daily_maya_db import DailyMayaDatabase
from maya_sawa.services.daily_maya_sources import validate_sources

NOW = datetime(2026, 12, 14, 0, 30, tzinfo=timezone.utc)


def revision(kind, code, number, content='內容'):
    return {'productType': kind, 'code': code, 'revision': number, 'updatedAt': NOW.isoformat(), 'content': content}


def client_with(rows, seen, approved_at=None):
    db = DailyMayaDatabase(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    if approved_at:
        row, _ = db.submit('2026-12-13', '稿', ['stock:2330:1'], approved_at)
        db.review(row['id'], 'approved', 'ok', approved_at)

    def changes(start, end):
        seen.append(start)
        return rows

    app = FastAPI()
    app.include_router(make_router(db, None, lambda request: False, lambda: NOW, changes=changes))
    return TestClient(app)


def test_lists_latest_revision_of_each_item_since_the_last_episode_macro_first():
    seen = []
    last = NOW - timedelta(hours=20)
    rows = [revision('stock', '2330', 3), revision('stock', '2330', 4, '新' * 500), revision('macro', 'US', 7),
            revision('research', '2330', 2)]

    body = client_with(rows, seen, approved_at=last).get('/market/daily-maya/updates').json()

    assert seen[0].replace(tzinfo=timezone.utc) == last
    assert [(u['productType'], u['code'], u['revision']) for u in body['updates']] == [
        ('macro', 'US', 7), ('research', '2330', 2), ('stock', '2330', 4)]
    assert body['updates'][0]['source'] == 'macro:US:7'
    # Not a citable kind: the writer gets the public address, which the source check accepts.
    assert body['updates'][1]['source'] == 'https://tymultiverse.cc/maya-sawa/market/dashboard/analysis/2330?productType=research'
    validate_sources([body['updates'][1]['source']], None)
    assert len(body['updates'][2]['excerpt']) == 300


def test_looks_back_one_day_when_there_is_no_earlier_episode():
    seen = []
    client_with([], seen).get('/market/daily-maya/updates')
    assert seen == [NOW - timedelta(days=1)]


def test_the_writer_also_gets_the_last_episode_so_it_can_follow_up_instead_of_repeating():
    body = client_with([], [], approved_at=NOW - timedelta(hours=20)).get('/market/daily-maya/updates').json()
    assert body['previous'] == {'day': '2026-12-13', 'title': None, 'content': '稿'}
    assert client_with([], []).get('/market/daily-maya/updates').json()['previous'] is None


def test_each_stock_comes_with_its_news_and_a_company_with_news_is_listed_even_when_its_analysis_did_not_change():
    """Without a key the event list has three holdings only, and a draft that skips a company with news is refused (2026-12-25)."""
    class Analyses:
        def read(self, kind, code):
            return {'analysis': None if code == '8888' else revision(kind, code, 5), 'history': []}

    def updates(events, analyses=Analyses()):
        async def figures():
            return {'1111': {'price': 1}, '2222-JP': {'price': 2}, '3333': {'price': 3}, '8888': {'price': 4}}
        db = DailyMayaDatabase(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
        app = FastAPI()
        app.include_router(make_router(db, analyses, lambda request: False, lambda: NOW,
                                       changes=lambda start, end: [revision('stock', '1111', 4), revision('macro', 'US', 7)],
                                       numbers=figures, events=events))
        return TestClient(app).get('/market/daily-maya/updates').json()['updates']

    async def news():
        return [{'code': '1111', 'name': '甲公司', 'type': 'investor_conference', 'date': '2026-12-20', 'highlight': True},
                {'code': '3333', 'name': '丙公司', 'type': 'volume_spike', 'date': '2026-12-12', 'highlight': True},
                {'code': '2222', 'name': '乙公司', 'type': 'volume_spike', 'date': '2026-12-12', 'highlight': True, 'market': 'JP'},
                {'code': '8888', 'name': '沒有分析', 'type': 'volume_spike', 'date': '2026-12-12', 'highlight': True},
                {'code': '9999', 'name': '沒在追蹤', 'type': 'volume_spike', 'date': '2026-12-12', 'highlight': True}]

    async def down():
        raise RuntimeError('event list down')

    rows = {u['code']: u for u in updates(news)}
    assert list(rows) == ['US', '1111', '2222-JP', '3333']               # macro first; nothing to cite for 8888, 9999 is not followed
    assert rows['1111']['events'] == [{'type': 'investor_conference', 'date': '2026-12-20', 'highlight': True}]
    assert rows['3333']['source'] == 'stock:3333:5' and rows['3333']['numbers'] == {'price': 3}
    assert rows['2222-JP']['events'][0]['type'] == 'volume_spike' and 'events' not in rows['US']
    assert [u['code'] for u in updates(down)] == ['US', '1111'] and 'events' not in updates(down)[1]


def test_each_stock_comes_with_its_figures_and_a_failure_only_leaves_them_out():
    """The writer has no key, so the summary of all holdings is closed to it (2026-12-25)."""
    rows = [revision('stock', '2330', 4), revision('stock', '6857-JP', 9), revision('stock', '9999', 1), revision('macro', 'US', 7)]

    def updates(numbers):
        db = DailyMayaDatabase(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
        app = FastAPI()
        app.include_router(make_router(db, None, lambda request: False, lambda: NOW, changes=lambda start, end: rows, numbers=numbers))
        return {u['code']: u.get('numbers') for u in TestClient(app).get('/market/daily-maya/updates').json()['updates']}

    async def figures():
        return {'2330': {'price': {'close': 1500}}, '6857-JP': {'price': {'close': 9}}, 'US': {'price': 1}}

    async def down():
        raise RuntimeError('database down')

    assert updates(figures) == {'US': None, '2330': {'price': {'close': 1500}}, '6857-JP': {'price': {'close': 9}}, '9999': None}
    assert updates(down) == {'US': None, '2330': None, '6857-JP': None, '9999': None}

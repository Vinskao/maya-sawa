from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.post_text import postable

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
READER = '【結論】買\n重點：x\n\n【給讀者】白話說明。\n\n細節'


@pytest.fixture
def outbox():
    return SocialOutbox(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))


def stock(code, content=READER):
    return {'id': f'stock:{code}:1', 'productType': 'stock', 'code': code, 'revision': 1, 'content': content}


def test_a_stock_without_any_report_is_not_postable_even_with_a_reader_section():
    macro = {'id': 'macro:US:1', 'productType': 'macro', 'code': 'US', 'revision': 1, 'content': READER}
    got = postable([stock('2330'), stock('7717'), macro], report_codes={'2330'})
    assert [s['code'] for s in got] == ['2330', 'US']          # macro needs no per-stock report
    assert len(postable([stock('7717')])) == 1                 # report_codes omitted: only the reader section is checked


def test_missing_report_codes_are_queued_once_and_resolved_when_a_report_arrives(outbox):
    outbox.wait_sync(['7717', '3711'], covered=set(), now=T0)
    outbox.wait_sync(['7717'], covered=set(), now=T0 + timedelta(hours=1))
    rows = {row['code']: row for row in outbox.wait_open()}
    assert set(rows) == {'7717', '3711'}
    assert rows['7717']['firstSeenAt'] == T0.isoformat() and rows['7717']['lastSeenAt'] == (T0 + timedelta(hours=1)).isoformat()

    outbox.wait_sync([], covered={'3711'}, now=T0 + timedelta(hours=2))      # a report now covers 3711
    assert [row['code'] for row in outbox.wait_open()] == ['7717']


def test_candidates_are_stored_deduplicated_and_survive_a_resync(outbox):
    outbox.wait_sync(['7717'], covered=set(), now=T0)
    item = {'url': 'https://mops.twse.com.tw/x.pdf', 'title': '萊德光電法說會簡報', 'publisher': 'MOPS', 'publishedAt': '2026-11-20'}
    assert outbox.wait_candidates('7717', [item, item, {'url': 'not a url', 'title': 'bad'}], T0) == 1
    outbox.wait_sync(['7717'], covered=set(), now=T0 + timedelta(hours=1))
    assert outbox.wait_open()[0]['candidates'] == [item]
    assert outbox.wait_candidates('9999', [item], T0) == 0                    # unknown code: nothing stored

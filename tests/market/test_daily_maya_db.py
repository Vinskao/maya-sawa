from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine

from maya_sawa.databases.daily_maya_db import DailyMayaDatabase


@pytest.fixture
def db():
    return DailyMayaDatabase(create_engine('sqlite:///:memory:'))


def test_proposal_is_private_until_reviewed_and_retry_is_idempotent(db):
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    proposal, created = db.submit('2026-11-03', '財報顯示需求改善。', ['stock:2330:2'], now)
    assert created and db.published() == []
    duplicate, created = db.submit('2026-11-03', '財報顯示需求改善。', ['stock:2330:2'], now)
    assert not created and duplicate['id'] == proposal['id']
    assert db.review(proposal['id'], 'approved', '來源已核對', now)
    assert db.published()[0]['content'] == '財報顯示需求改善。'
    assert not db.review(proposal['id'], 'approved', '再次核准', now)


def test_rejection_never_publishes_and_reviewer_must_explain(db):
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    row, _ = db.submit('2026-11-03', '未經確認的說法', ['macro:MACRO:1'], now)
    with pytest.raises(ValueError):
        db.review(row['id'], 'approved', '', now)
    assert db.review(row['id'], 'rejected', '來源不符', now)
    assert db.published() == []


def test_published_filters_day_before_limit_and_ignores_pending(db):
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    older, _ = db.submit('2026-11-02', 'Older approved', ['stock:2330:2'], now)
    newer, _ = db.submit('2026-11-03', 'Newer approved', ['stock:2330:2'], now)
    db.submit('2026-11-04', 'Pending', ['stock:2330:2'], now)
    for row in (older, newer):
        assert db.review(row['id'], 'approved', 'Verified', now)
    assert [row['id'] for row in db.published(limit=1)] == [newer['id']]
    assert [row['id'] for row in db.published(day='2026-11-02', limit=1)] == [older['id']]
    assert db.published(day='2026-11-04', limit=1) == []


def test_pending_inbox_is_bounded_and_only_lists_pending(db):
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    first, _ = db.submit('2026-11-03', '第一份', ['stock:2330:2'], now, limit=2)
    db.submit('2026-11-03', '第二份', ['stock:2330:2'], now, limit=2)
    with pytest.raises(OverflowError):
        db.submit('2026-11-03', '第三份', ['stock:2330:2'], now, limit=2)
    assert len(db.pending()) == 2
    assert db.review(first['id'], 'rejected', '來源不符', now)
    assert len(db.pending()) == 1


def test_a_rejected_draft_can_be_read_back_for_its_day_so_the_rewrite_can_reuse_what_was_good(db):
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    rejected, _ = db.submit('2026-11-03', '第一段可用。第二段有錯。', ['stock:2330:2'], now, title='標題', reading='閱讀版')
    other_day, _ = db.submit('2026-11-02', '昨天的稿', ['stock:2330:2'], now)
    pending, _ = db.submit('2026-11-03', '還在審的稿', ['stock:2330:2'], now)
    db.review(rejected['id'], 'rejected', '第二段的營收數字用舊一期', now)
    db.review(other_day['id'], 'rejected', '昨天退的', now)
    rows = db.by_status('rejected', '2026-11-03')
    assert [row['id'] for row in rows] == [rejected['id']]
    assert rows[0]['content'] == '第一段可用。第二段有錯。' and rows[0]['reading'] == '閱讀版'
    assert rows[0]['reviewNote'] == '第二段的營收數字用舊一期'
    assert [row['id'] for row in db.by_status('pending', '2026-11-03')] == [pending['id']]

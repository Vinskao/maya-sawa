"""Explicit finalization (2026-12-01): a skill becomes an article only after an admin finalized it at a Git commit.
The first article can only be published from that commit; later versions update the same article and record the
source commit and the article revision."""
import pytest

from maya_sawa.services.blog import BlogService
from maya_sawa.services.skill_article import Rejected, publish_skill_article
from maya_sawa.services.skill_finalization import SkillFinalizations
from tests.blog.test_blog import Store
from tests.blog.test_blog_markdown import MD

C1, C2 = 'a' * 40, 'b' * 40
CHART = '\n```mermaid\nflowchart TD\n  A["訊息進來"] --> B["交易提交"]\n```\n'
ARTICLE = MD.replace('slug: engineering-log', 'slug: skill-ty-mq') + CHART


@pytest.fixture
def parts():
    store = Store()
    return BlogService(store), SkillFinalizations(store)


def test_finalize_records_the_commit_and_is_idempotent_for_the_same_commit(parts):
    _, fin = parts
    first = fin.finalize('ty-mq', C1, 'admin-1')
    assert first['commit'] == C1 and first['finalizedBy'] == 'admin-1' and first['publications'] == []
    assert fin.finalize('ty-mq', C1, 'admin-2')['finalizedBy'] == 'admin-1'  # same commit: nothing changes
    assert fin.finalize('ty-mq', C2, 'admin-2')['commit'] == C2  # a new version of the skill: re-finalize


@pytest.mark.parametrize('skill, commit', [('Bad Name', C1), ('ty-mq', 'main'), ('ty-mq', 'A' * 40), ('ty-mq', 'a' * 39)])
def test_finalize_rejects_bad_names_and_non_commit_ids(parts, skill, commit):
    _, fin = parts
    with pytest.raises(ValueError):
        fin.finalize(skill, commit, 'admin')


def test_publishing_is_refused_until_the_skill_is_finalized(parts):
    service, fin = parts
    with pytest.raises(Rejected) as exc:
        publish_skill_article(service, ARTICLE, None, finalizations=fin, source_commit=C1)
    assert exc.value.status == 409 and exc.value.detail == {'blocked': ['not-finalized']}
    assert service.list() == []


def test_the_first_article_needs_the_finalized_commit(parts):
    service, fin = parts
    fin.finalize('ty-mq', C1, 'admin')
    for wrong in (None, C2):
        with pytest.raises(Rejected) as exc:
            publish_skill_article(service, ARTICLE, None, finalizations=fin, source_commit=wrong)
        assert exc.value.detail == {'blocked': ['commit-mismatch']}
    assert service.list() == []
    publish_skill_article(service, ARTICLE, None, finalizations=fin, source_commit=C1)
    assert service.read('skill-ty-mq')['title'] == '工程紀錄'


def test_later_versions_update_the_same_article_and_record_commit_and_revision(parts):
    service, fin = parts
    fin.finalize('ty-mq', C1, 'admin')
    publish_skill_article(service, ARTICLE, None, finalizations=fin, source_commit=C1)
    first_revision = service.read('skill-ty-mq', admin=True)['published']
    fin.finalize('ty-mq', C2, 'admin')
    publish_skill_article(service, ARTICLE.replace('測試先行', '第二版'), None, finalizations=fin, source_commit=C2)
    assert len(service.list()) == 1  # same article
    assert '第二版' in service.read('skill-ty-mq')['content']
    record = fin.get('ty-mq')
    assert [(p['commit'], p['slug']) for p in record['publications']] == [(C1, 'skill-ty-mq'), (C2, 'skill-ty-mq')]
    assert record['publications'][0]['revision'] == first_revision
    assert record['publications'][1]['revision'] != first_revision


def test_the_old_commit_cannot_publish_after_a_newer_finalization(parts):
    service, fin = parts
    fin.finalize('ty-mq', C1, 'admin')
    publish_skill_article(service, ARTICLE, None, finalizations=fin, source_commit=C1)
    fin.finalize('ty-mq', C2, 'admin')
    with pytest.raises(Rejected) as exc:
        publish_skill_article(service, ARTICLE, None, finalizations=fin, source_commit=C1)
    assert exc.value.detail == {'blocked': ['commit-mismatch']}


def test_the_content_filter_still_applies_after_finalization(parts):
    service, fin = parts
    fin.finalize('ty-mq', C1, 'admin')
    with pytest.raises(Rejected) as exc:
        publish_skill_article(service, ARTICLE + '\nNSFW\n', None, finalizations=fin, source_commit=C1)
    assert 'adult' in exc.value.detail['blocked']
    assert fin.get('ty-mq')['publications'] == []

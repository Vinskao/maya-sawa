"""One shared skill = one article: the agent key may create or update skill-* articles only, and only clean ones."""
import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api.blog import get_blog, router
from maya_sawa.core.auth.keycloak import require_manage_users
from maya_sawa.services.blog import BlogService
from maya_sawa.services.skill_finalization import SkillFinalizations
from tests.blog.test_blog_markdown import MD, Store

CHART = '\n```mermaid\nflowchart TD\n  A["訊息進來"] --> B["交易提交"]\n  B --> C["回覆確認後 ack"]\n```\n'
SKILL = MD.replace('slug: engineering-log', 'slug: skill-ty-multiverse-mq') + CHART
COMMIT = 'c' * 40


def client_for(monkeypatch):
    monkeypatch.setenv('MARKET_AGENT_KEY_SHA256', hashlib.sha256(b'k').hexdigest())
    service = BlogService(Store())
    SkillFinalizations(service.store).finalize('ty-multiverse-mq', COMMIT, 'admin')  # the gate: finalized at COMMIT
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_blog] = lambda: service
    app.dependency_overrides[require_manage_users] = lambda: {'sub': 'admin-1'}
    client = TestClient(app)
    return service, lambda md, key='k', commit=COMMIT: client.post(
        '/blog/agent/skill-article', json={'markdown': md, 'sourceCommit': commit}, headers={'X-Market-Agent-Key': key})


def test_key_is_required_and_only_skill_slugs_are_accepted(monkeypatch):
    _, send = client_for(monkeypatch)
    assert send(SKILL, 'wrong').status_code == 401
    assert send(MD + CHART).status_code == 422


def test_creates_publishes_then_updates_the_same_article(monkeypatch):
    service, send = client_for(monkeypatch)
    assert send(SKILL).status_code == 200
    assert service.read('skill-ty-multiverse-mq')['title'] == '工程紀錄'
    assert send(SKILL.replace('測試先行', '改寫後')).status_code == 200
    assert '改寫後' in service.read('skill-ty-multiverse-mq')['content']


def test_flowchart_is_required_and_must_be_phone_readable(monkeypatch):
    _, send = client_for(monkeypatch)
    no_chart = send(SKILL.replace(CHART, ''))
    assert no_chart.status_code == 422 and 'flowchart' in str(no_chart.json())
    long = SKILL.replace('訊息進來', '這是一個非常非常非常長而且手機上一定看不清楚的標籤文字')
    assert send(long).status_code == 422


def test_adult_or_secret_content_is_rejected_without_echoing_it(monkeypatch):
    service, send = client_for(monkeypatch)
    response = send(SKILL + '\n穿衣時也顯示陰毛\nTOKEN=abcd1234secret\n')
    assert response.status_code == 422
    body = str(response.json())
    assert 'adult' in body and 'secret:assignment' in body and '陰毛' not in body and 'abcd1234' not in body
    assert service.list() == []


def test_social_card_is_public_for_published_articles_only(monkeypatch):
    service, send = client_for(monkeypatch)
    from maya_sawa.services.social import blog_social
    monkeypatch.setattr(blog_social, 'render_card', lambda article, index: b'\x89PNG' if index == 0 else (_ for _ in ()).throw(IndexError(index)))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_blog] = lambda: service
    client = TestClient(app)
    assert client.get('/blog/social/cards/skill-ty-multiverse-mq/0.png').status_code == 404
    assert send(SKILL).status_code == 200
    ok = client.get('/blog/social/cards/skill-ty-multiverse-mq/0.png')
    assert ok.status_code == 200 and ok.headers['content-type'] == 'image/png'
    assert client.get('/blog/social/cards/skill-ty-multiverse-mq/5.png').status_code == 404


def test_publishing_over_http_is_refused_without_finalization_or_with_the_wrong_commit(monkeypatch):
    service, send = client_for(monkeypatch)
    wrong = send(SKILL, commit='d' * 40)
    assert wrong.status_code == 409 and wrong.json()['detail'] == {'blocked': ['commit-mismatch']}
    other = send(SKILL.replace('skill-ty-multiverse-mq', 'skill-never-finalized'))
    assert other.status_code == 409 and other.json()['detail'] == {'blocked': ['not-finalized']}
    assert service.list() == []


def test_admin_finalizes_a_skill_but_the_agent_key_cannot(monkeypatch):
    service, send = client_for(monkeypatch)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_blog] = lambda: service
    client = TestClient(app)
    body = {'commit': 'e' * 40}
    # the agent key is not an admin: no Keycloak admin identity, no finalization
    assert client.post('/blog/admin/skills/new-skill/finalize', json=body, headers={'X-Market-Agent-Key': 'k'}).status_code in (401, 403)
    app.dependency_overrides[require_manage_users] = lambda: {'sub': 'admin-1'}
    done = client.post('/blog/admin/skills/new-skill/finalize', json=body)
    assert done.status_code == 200 and done.json()['commit'] == 'e' * 40 and done.json()['finalizedBy'] == 'admin-1'
    assert client.post('/blog/admin/skills/new-skill/finalize', json={'commit': 'main'}).status_code == 422
    assert client.post('/blog/admin/skills/Bad Name/finalize', json=body).status_code in (404, 422)


def test_pod_tool_finalizes_then_publishes_with_the_commit():
    import io
    import json
    from maya_sawa.tools.skill_article import main
    service = BlogService(Store())
    out = io.StringIO()
    assert main(io.StringIO(''), out, service, ['finalize', 'ty-multiverse-mq', COMMIT]) == 0
    assert json.loads(out.getvalue())['commit'] == COMMIT
    out = io.StringIO()
    assert main(io.StringIO(SKILL), out, service, ['publish', '--commit', 'f' * 40]) == 1
    assert json.loads(out.getvalue())['detail'] == {'blocked': ['commit-mismatch']}
    out = io.StringIO()
    assert main(io.StringIO(SKILL), out, service, ['publish', '--commit', COMMIT]) == 0
    assert json.loads(out.getvalue())['ok'] is True
    assert SkillFinalizations(service.store).get('ty-multiverse-mq')['publications'][0]['commit'] == COMMIT

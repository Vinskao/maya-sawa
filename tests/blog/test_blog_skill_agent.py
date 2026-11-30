"""One shared skill = one article: the agent key may create or update skill-* articles only, and only clean ones."""
import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api.blog import get_blog, router
from maya_sawa.services.blog import BlogService
from tests.blog.test_blog_markdown import MD, Store

CHART = '\n```mermaid\nflowchart TD\n  A["訊息進來"] --> B["交易提交"]\n  B --> C["回覆確認後 ack"]\n```\n'
SKILL = MD.replace('slug: engineering-log', 'slug: skill-ty-multiverse-mq') + CHART


def client_for(monkeypatch):
    monkeypatch.setenv('MARKET_AGENT_KEY_SHA256', hashlib.sha256(b'k').hexdigest())
    service = BlogService(Store())
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_blog] = lambda: service
    client = TestClient(app)
    return service, lambda md, key='k': client.post('/blog/agent/skill-article', json={'markdown': md},
                                                   headers={'X-Market-Agent-Key': key})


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


def test_pod_tool_publishes_the_same_way_and_reports_rejections():
    import io
    import json
    from maya_sawa.tools.skill_article import main
    service = BlogService(Store())
    out = io.StringIO()
    assert main(io.StringIO(SKILL), out, service) == 0
    assert json.loads(out.getvalue())['ok'] is True
    assert service.read('skill-ty-multiverse-mq')['title'] == '工程紀錄'
    out = io.StringIO()
    assert main(io.StringIO(SKILL + '\nNSFW mod\n'), out, service) == 1
    assert json.loads(out.getvalue())['detail'] == {'blocked': ['adult']}

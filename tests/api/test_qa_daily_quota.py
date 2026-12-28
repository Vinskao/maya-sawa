"""2026-12-10: the QA chat runs on the paid Gemini key, so it has a daily allowance.

Guests cannot use it, logged-in users without special roles get 3 questions a day,
other privileged accounts get a larger daily allowance, and only chiaki is unlimited.
"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api import qa
from maya_sawa.core.services import qa_daily_quota


class Store:
    def similarity_search(self, *args, **kwargs): return []


class Chain:
    calls = 0

    def get_answer(self, *args, **kwargs):
        Chain.calls += 1
        return {"answer": "ok", "sources": []}

    get_work_answer = get_answer


def make_client(monkeypatch, claims):
    Chain.calls = 0
    qa_daily_quota._memory_counts.clear()
    monkeypatch.setattr(qa_daily_quota, "get_pool_manager", lambda: type("P", (), {"get_redis_connection": lambda self: None})())
    monkeypatch.setattr(qa, "enforce_qa_rate_limit", lambda request: claims)
    monkeypatch.setattr(qa, "get_vector_store", lambda: Store())
    monkeypatch.setattr(qa, "get_qa_chain", lambda: Chain())
    monkeypatch.setattr(qa, "get_chat_history", lambda: type("H", (), {"save_conversation": lambda self, **kw: None})())
    app = FastAPI()
    app.include_router(qa.router)
    return TestClient(app)


def ask(client):
    return client.post(f"{qa.router.prefix}/query", json={"text": "你好", "user_id": "u"}).json()


def test_guest_cannot_use_the_chat(monkeypatch):
    body = ask(make_client(monkeypatch, None))
    assert body["answer"] == qa_daily_quota.refusal_answer("login_required", "chinese", 0) and body["quota"]["reason"] == "login_required"
    assert Chain.calls == 0


def test_plain_user_gets_three_per_day(monkeypatch):
    client = make_client(monkeypatch, {"sub": "s1", "preferred_username": "someone", "_roles": [], "_is_manage_users": False})
    answers = [ask(client) for _ in range(4)]
    assert [a["answer"] for a in answers[:3]] == ["ok", "ok", "ok"]
    assert answers[3]["quota"]["reason"] == "daily_limit" and Chain.calls == 3


def test_privileged_user_is_still_limited_but_higher(monkeypatch):
    client = make_client(monkeypatch, {"sub": "s2", "preferred_username": "admin2", "_roles": ["manage-users"], "_is_manage_users": True})
    limit = qa_daily_quota.Config.QA_DAILY_LIMIT_PRIVILEGED
    assert limit > qa_daily_quota.Config.QA_DAILY_LIMIT_STANDARD
    for _ in range(limit):
        assert ask(client)["answer"] == "ok"
    assert ask(client)["quota"]["reason"] == "daily_limit"


def test_chiaki_is_unlimited(monkeypatch):
    client = make_client(monkeypatch, {"sub": "s3", "preferred_username": "Chiaki", "_roles": [], "_is_manage_users": False})
    for _ in range(30):
        assert ask(client)["answer"] == "ok"


def test_english_refusals():
    assert "log in" in qa_daily_quota.refusal_answer("login_required", "english", 3).lower()
    assert "3" in qa_daily_quota.refusal_answer("daily_limit", "english", 3)


def test_qa_uses_gemini_flash_when_key_set(monkeypatch):
    from maya_sawa.core.qa.qa_chain import qa_llm_kwargs
    from maya_sawa.core.config.config import Config
    base = {"MODEL": "gpt-4.1-nano", "TEMPERATURE": 0.7, "MAX_TOKENS": 2000}
    monkeypatch.setattr(Config, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(Config, "QA_LLM_PROVIDER", "gemini")
    kw = qa_llm_kwargs(base)
    assert "flash" in kw["model"] and "generativelanguage" in kw["base_url"]
    monkeypatch.setattr(Config, "GEMINI_API_KEY", None)
    assert qa_llm_kwargs(base)["model"] == "gpt-4.1-nano"


def test_unlimited_list_can_hold_the_sign_in_email(monkeypatch):
    monkeypatch.setattr(qa_daily_quota.Config, "QA_UNLIMITED_USERNAMES", "chiaki,Owner@Example.com")
    client = make_client(monkeypatch, {"sub": "s9", "preferred_username": "owner@example.com", "_roles": [], "_is_manage_users": False})
    for _ in range(10):
        assert ask(client)["answer"] == "ok"

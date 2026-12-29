"""2026-12-30: the owner asked for one total limit on Gemini, so every request to it takes its cost from the day's budget first."""
import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import market_reports, qa
from maya_sawa.core.config.config import Config
from maya_sawa.core.qa import qa_chain
from maya_sawa.core.services import qa_daily_quota
from maya_sawa.databases.gemini_budget_db import GeminiBudgetDatabase
from maya_sawa.services import embedding_service, gemini_budget, investor_conferences, news_digest
from maya_sawa.services.gemini_models import MODEL, SPARE

MEMBER = {"sub": "m1", "preferred_username": "member@example.com", "_roles": ["member"], "_is_manage_users": False}
OWNER = {"sub": "o1", "preferred_username": "owner@example.com", "_roles": ["manage-users"], "_is_manage_users": True}


@pytest.fixture
def budget(monkeypatch):
    db = GeminiBudgetDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))
    monkeypatch.setattr(gemini_budget, "_db", db)
    monkeypatch.setattr(gemini_budget, "_today", lambda: date(2026, 12, 30))
    monkeypatch.setattr(Config, "GEMINI_DAILY_BUDGET_USD", 1.0)
    monkeypatch.setattr(Config, "GEMINI_MEMBER_SHARE", 0.5)
    monkeypatch.setattr(qa_daily_quota, "get_pool_manager", lambda: type("P", (), {"get_redis_connection": lambda self: None})())
    qa_daily_quota._memory_counts.clear()
    return db


def spend(db, usd):
    assert db.take(date(2026, 12, 30), int(usd * 1_000_000), 10**9)


class Down:
    def spent(self, day): raise RuntimeError("database down")
    def take(self, *args): raise RuntimeError("database down")


class Wire:
    """Stands in for the network: counts what would have reached Gemini."""

    def __init__(self, body=None):
        self.sent, self.body = 0, body or {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

    def post(self, *args, **kwargs):
        self.sent += 1
        return httpx.Response(200, json=self.body, request=httpx.Request("POST", "https://example.test"))

    def close(self): pass


def test_the_budget_is_never_passed_and_a_new_day_starts_at_zero(budget, monkeypatch):
    cost = gemini_budget.cost_micros(MODEL, 100_000)
    allowed = 0
    with pytest.raises(gemini_budget.BudgetReached):
        while True:
            gemini_budget.reserve(MODEL, 100_000)
            allowed += 1
    assert allowed == 1_000_000 // cost and budget.spent(date(2026, 12, 30)) <= 1_000_000
    monkeypatch.setattr(gemini_budget, "_today", lambda: date(2026, 12, 31))
    gemini_budget.reserve(MODEL, 100_000)


def test_the_day_is_a_taipei_day(monkeypatch):
    from datetime import datetime, timezone

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return datetime(2026, 12, 29, 16, 30, tzinfo=timezone.utc).astimezone(tz)   # 00:30 Taipei
    monkeypatch.setattr(gemini_budget, "datetime", Clock)
    assert gemini_budget._today() == date(2026, 12, 30)


def test_parallel_requests_cannot_overshoot_together(tmp_path):
    db = GeminiBudgetDatabase(create_engine(f"sqlite:///{tmp_path}/b.db", connect_args={"timeout": 30}))
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: db.take(date(2026, 12, 30), 100, 1000), range(40)))
    assert sum(results) == 10 and db.spent(date(2026, 12, 30)) == 1000


def test_prices_follow_the_model_and_an_unknown_model_counts_as_the_dearest():
    assert gemini_budget.cost_micros(MODEL, 1_000_000, 0) == 100_000
    assert gemini_budget.cost_micros(gemini_budget.EMBEDDING, 1_000_000, 0) == 150_000
    assert gemini_budget.cost_micros("something-new", 1000, search=True) == gemini_budget.cost_micros(SPARE, 1000, search=True)
    assert embedding_service.EmbeddingService().model_name in gemini_budget.PRICES


@pytest.mark.parametrize("state", ["used up", "count unreadable"])
def test_no_way_to_gemini_sends_anything_without_budget(budget, monkeypatch, state):
    if state == "used up":
        spend(budget, 1)
    else:
        monkeypatch.setattr(gemini_budget, "_db", Down())
    wire = Wire()
    monkeypatch.setattr(httpx, "post", wire.post)
    service = embedding_service.EmbeddingService()
    monkeypatch.setattr(service, "api_key", "k")
    with pytest.raises(gemini_budget.BudgetReached):
        service.embed_query("CoWoS")
    assert news_digest.gemini_summary("prompt", "k", wire) is None
    assert news_digest.gemini_summary("prompt", "k", wire, search=True) is None
    assert investor_conferences._read_deck(wire, "pdf", "prompt", "k") is None
    from maya_sawa.api.ai_visibility import ask_gemini
    with pytest.raises(gemini_budget.BudgetReached):
        ask_gemini("keyword", "k")
    with pytest.raises(gemini_budget.BudgetReached):
        gemini_budget.reserve_chat_request(httpx.Request("POST", "https://x.test", json={"model": MODEL, "messages": [{"content": "hi"}]}))
    assert wire.sent == 0


def test_every_way_to_gemini_is_counted(budget, monkeypatch):
    wire = Wire({"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "embeddings": [{"values": [1.0]}]})
    monkeypatch.setattr(httpx, "post", wire.post)
    service = embedding_service.EmbeddingService()
    monkeypatch.setattr(service, "api_key", "k")
    from maya_sawa.api.ai_visibility import ask_gemini
    before = 0
    for call in (lambda: service.embed_query("CoWoS"), lambda: news_digest.gemini_summary("prompt", "k", wire),
                 lambda: investor_conferences._read_deck(wire, "pdf", "prompt", "k"), lambda: ask_gemini("keyword", "k")):
        call()
        now = budget.spent(date(2026, 12, 30))
        assert now > before
        before = now
    assert wire.sent == 4


def test_the_chat_model_counts_each_request_through_its_client(budget, monkeypatch):
    monkeypatch.setattr(Config, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(Config, "QA_LLM_PROVIDER", "gemini")
    sent = []

    def answer(request):
        sent.append(request)
        return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 1, "model": MODEL, "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]})
    client = httpx.Client(transport=httpx.MockTransport(answer), event_hooks=qa_chain._gemini_http_client().event_hooks)
    monkeypatch.setattr(qa_chain, "_gemini_http_client", lambda: client)
    llm = qa_chain.qa_llm({"MODEL": "gpt-4.1-nano", "TEMPERATURE": 0.7, "MAX_TOKENS": 2000})
    assert llm.invoke("你好" * 500).content == "ok"
    assert len(sent) == 1 and budget.spent(date(2026, 12, 30)) == gemini_budget.cost_micros(MODEL, 1000, 2000)
    spend(budget, 1 - budget.spent(date(2026, 12, 30)) / 1_000_000)
    with pytest.raises(Exception):
        llm.invoke("你好")
    assert len(sent) == 1


def test_every_file_that_names_the_gemini_address_takes_from_the_budget():
    root = Path(gemini_budget.__file__).parents[1]
    callers = {p.relative_to(root).as_posix() for p in root.rglob("*.py")
               if "generativelanguage" in p.read_text(encoding="utf-8") or "google.generativeai" in p.read_text(encoding="utf-8")}
    callers -= {"core/config/config.py"}   # holds the address of the chat endpoint; core/qa/qa_chain.py calls it
    assert callers and all("gemini_budget.reserve" in (root / name).read_text(encoding="utf-8") for name in callers | {"core/qa/qa_chain.py"})


# ---- the chat ----

class Chain:
    calls = 0

    def get_answer(self, *args, **kwargs):
        Chain.calls += 1
        return {"answer": "ok", "sources": []}

    get_work_answer = get_answer


def chat(monkeypatch, claims):
    Chain.calls = 0
    monkeypatch.setattr(qa, "enforce_qa_rate_limit", lambda request: claims)
    monkeypatch.setattr(qa, "get_vector_store", lambda: type("S", (), {"similarity_search": lambda self, *a, **k: []})())
    monkeypatch.setattr(qa, "get_qa_chain", lambda: Chain())
    monkeypatch.setattr(qa, "get_chat_history", lambda: type("H", (), {"save_conversation": lambda self, **kw: None})())
    app = FastAPI()
    app.include_router(qa.router)
    client = TestClient(app)
    return lambda text="你好", **extra: client.post("/qa/query", json={"text": text, **extra}).json()


def test_members_stop_at_half_and_the_owner_goes_on_to_the_end(budget, monkeypatch):
    spend(budget, 0.5)
    refused = chat(monkeypatch, MEMBER)()
    assert refused["quota"]["reason"] == "site_limit" and "午夜" in refused["answer"] and Chain.calls == 0
    assert chat(monkeypatch, OWNER)()["answer"] == "ok"
    spend(budget, 0.5)
    assert chat(monkeypatch, OWNER)()["quota"]["reason"] == "site_limit" and Chain.calls == 0


def test_an_account_without_a_question_limit_is_still_under_the_total(budget, monkeypatch):
    monkeypatch.setattr(Config, "QA_UNLIMITED_USERNAMES", "member@example.com")
    ask = chat(monkeypatch, MEMBER)
    assert [ask()["answer"] for _ in range(5)] == ["ok"] * 5
    spend(budget, 1)
    assert ask()["quota"]["reason"] == "site_limit" and Chain.calls == 5


def test_an_unreadable_count_refuses_the_question(budget, monkeypatch):
    monkeypatch.setattr(gemini_budget, "_db", Down())
    assert chat(monkeypatch, OWNER)()["quota"]["reason"] == "site_limit" and Chain.calls == 0


def test_a_refusal_for_the_site_does_not_use_up_the_members_own_questions(budget, monkeypatch):
    spend(budget, 0.6)
    chat(monkeypatch, MEMBER)()
    assert qa_daily_quota._memory_counts == {}


def test_a_question_that_is_too_long_is_refused_before_it_counts(budget, monkeypatch):
    ask = chat(monkeypatch, MEMBER)
    refused = ask("長" * 2001)
    assert refused["quota"] == {"reason": "too_long", "limit": 2000} and "2000" in refused["answer"]
    assert Chain.calls == 0 and qa_daily_quota._memory_counts == {}
    assert ask("長" * 2000)["answer"] == "ok"


# ---- the semantic report search ----

def search(monkeypatch, claims):
    embedded = []
    monkeypatch.setattr(market_reports, "get_embedding_service", lambda: type("E", (), {"embed_query": lambda self, q: embedded.append(q) or [0.0]})())
    monkeypatch.setattr(market_reports, "market_reports_db", type("D", (), {"search_chunks": lambda self, vector, **kw: []})())

    def limiter(request, *, allow_anonymous):
        if not claims and not allow_anonymous:
            raise HTTPException(status_code=401, detail="Bearer token required")
        return claims
    monkeypatch.setattr(market_reports, "enforce_ai_rate_limit", limiter)
    app = FastAPI()
    app.include_router(market_reports.router)
    client = TestClient(app)
    return embedded, lambda **headers: client.get("/market/reports/search?q=CoWoS", headers=headers)


def test_a_signed_out_search_is_refused_before_gemini(budget, monkeypatch):
    embedded, ask = search(monkeypatch, None)
    assert ask().status_code == 401 and embedded == []


def test_the_real_app_refuses_a_signed_out_search_too(monkeypatch):
    from maya_sawa.core import security
    from maya_sawa.main import app
    monkeypatch.setattr(security.SecurityMiddleware, "_rate_limited", staticmethod(lambda *a: False))
    monkeypatch.setattr(market_reports, "get_embedding_service", lambda: pytest.fail("reached Gemini"))
    for prefix in ("", "/maya-sawa"):
        assert TestClient(app, raise_server_exceptions=False).get(f"{prefix}/market/reports/search?q=CoWoS").status_code == 401


def test_a_members_searches_count_as_their_questions(budget, monkeypatch):
    embedded, ask = search(monkeypatch, MEMBER)
    assert [ask().status_code for _ in range(4)] == [200, 200, 200, 429] and len(embedded) == 3


def test_the_schedules_key_searches_without_a_sign_in(budget, monkeypatch):
    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"key").hexdigest())
    embedded, ask = search(monkeypatch, None)
    assert [ask(**{"X-Market-Agent-Key": "key"}).status_code for _ in range(5)] == [200] * 5 and len(embedded) == 5
    assert ask(**{"X-Market-Agent-Key": "wrong"}).status_code == 401 and len(embedded) == 5


# ---- uploads ----

@pytest.mark.parametrize("visibility,usd,indexed", [("owner", 0, 500), ("owner", 0.5, 0), ("public", 0.5, 600)])
def test_a_member_report_is_embedded_up_to_a_size_and_only_in_the_members_share(budget, monkeypatch, visibility, usd, indexed):
    if usd:
        spend(budget, usd)
    saved = {"chunks": 0}

    class Reports:
        def get_report(self, report_id, include_pdf=False):
            return {"id": "r", "status": "queued", "visibility": visibility, "title": "t", "publisher": "p"}, b"pdf", "m1"
        def update_upload_extracted(self, *args): saved["text"] = True
        def add_chunks(self, report_id, chunks, vectors): saved["chunks"] = len(chunks) if len(chunks) == len(vectors) else -1
        def set_upload_status(self, report_id, status, *reason): saved["status"] = status

    monkeypatch.setattr(market_reports, "market_reports_db", Reports())
    monkeypatch.setattr(market_reports, "extract_pdf_pages", lambda pdf: ["x"])
    monkeypatch.setattr(market_reports, "review_report_pages", lambda texts: type("R", (), {"flagged": False})())
    monkeypatch.setattr(market_reports, "chunk_pages", lambda pages: [{"page": 1, "seq": n, "text": "x" * 800} for n in range(600)])
    monkeypatch.setattr(market_reports, "get_embedding_service", lambda: type("E", (), {"embed_documents": lambda self, texts: [[0.0]] * len(texts)})())
    asyncio.run(market_reports.process_queued_report("r"))
    assert saved["chunks"] == indexed and saved["text"]
    assert saved["status"] == ("awaiting_review" if visibility == "owner" else "claims_pending")

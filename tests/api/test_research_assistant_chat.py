"""2026-12-28: visitors may talk to the four research assistants, about work only."""
import pytest

from maya_sawa.api import qa
from maya_sawa.core.qa.qa_chain import QAChain
from maya_sawa.services.market_presenters import ASSISTANTS, assistant_named
from tests.api.test_qa_daily_quota import make_client


class Chain:
    def get_answer(self, *args, **kwargs): return {"answer": "character", "sources": []}
    def get_work_answer(self, query, documents, assistant): return {"answer": f"work:{assistant['name']}", "sources": []}


@pytest.mark.parametrize("name, admin, answer", [
    ("Yui", False, "work:Yui"), ("yui ", False, "work:Yui"), ("Yui", True, "character"), ("Maya", False, "character")])
def test_only_an_administrator_meets_the_character(monkeypatch, name, admin, answer):
    client = make_client(monkeypatch, {"sub": name + str(admin), "preferred_username": "x", "_roles": [], "_is_manage_users": admin})
    monkeypatch.setattr(qa, "get_qa_chain", lambda: Chain())
    body = client.post(f"{qa.router.prefix}/query", json={"text": "你好", "user_id": "u", "name": name}).json()
    assert body["answer"] == answer


@pytest.mark.parametrize("assistant", ASSISTANTS, ids=lambda one: one["id"])
def test_the_work_answer_never_reads_the_profile(assistant):
    chain = QAChain.__new__(QAChain)  # no profile_manager at all: touching it would fail
    seen = []
    chain._apply_chat_settings = lambda: None
    chain.llm = type("L", (), {"invoke": lambda self, prompt: seen.append(prompt) or type("R", (), {"content": "ok"})()})()
    assert chain.get_work_answer("你是誰", [], assistant)["answer"] == "ok"
    assert assistant["role"] in seen[0] and assistant["covers"] in seen[0] and "images/people" not in seen[0]
    assert assistant_named(assistant["name"]) == assistant

"""2026-12-28: only administrators talk to the characters. Everybody else talks to the research team about work."""
import pytest

from maya_sawa.api import qa
from maya_sawa.core.qa.qa_chain import QAChain
from maya_sawa.services.market_presenters import team_member
from tests.api.test_qa_daily_quota import make_client

TEAM = ("Maya", "陳子晴", "Uiobbeci", "Kagura", "Shuan", "Yui", "Doire")


class Chain:
    def get_answer(self, *args, **kwargs): return {"answer": "character", "sources": []}
    def get_work_answer(self, query, documents, name): return {"answer": f"work:{name}", "sources": []}


@pytest.mark.parametrize("name, admin, answer", [
    ("Yui", False, "work:Yui"), ("Maya", False, "work:Maya"), ("Miku", False, "work:Miku"), ("Yui", True, "character"), ("Maya", True, "character")])
def test_only_an_administrator_meets_the_character(monkeypatch, name, admin, answer):
    client = make_client(monkeypatch, {"sub": name + str(admin), "preferred_username": "x", "_roles": [], "_is_manage_users": admin})
    monkeypatch.setattr(qa, "get_qa_chain", lambda: Chain())
    body = client.post(f"{qa.router.prefix}/query", json={"text": "Miku 是誰", "user_id": "u", "name": name}).json()
    assert body["answer"] == answer


def asked(name, reply="ok", query="Yui 是誰"):
    chain = QAChain.__new__(QAChain)  # no profile_manager and no personality_builder: touching either would fail
    seen = []
    chain._apply_model_settings = lambda: None
    chain.llm = type("L", (), {"invoke": lambda self, prompt: seen.append(prompt) or type("R", (), {"content": reply})()})()
    return chain.get_work_answer(query, [], name)["answer"], seen[0]


@pytest.mark.parametrize("name", TEAM)
def test_the_work_answer_knows_the_jobs_and_never_reads_a_profile(name):
    answer, prompt = asked(name)
    assert answer == "ok" and f"AI {team_member(name)['role']} {name}。" in prompt
    assert all(one in prompt for one in TEAM) and "images/people" not in prompt


def test_somebody_outside_the_team_is_answered_by_maya_and_pictures_are_cut():
    answer, prompt = asked("Miku", reply="看 https://tymultiverse.cc/images/people/Yui.png 這張")
    assert "基金經理人 Maya。" in prompt and "images/people" not in answer


def test_a_private_question_is_waved_off_like_a_person_would():
    # 2026-12-28: answers sent people to the team page or said 「不談私生活」, which sounded stiff
    _, prompt = asked("Doire", query="你有什麼興趣？")
    assert "輕鬆帶過" in prompt and "不要編出具體的私人細節" in prompt and "不要叫人去看介紹頁" in prompt

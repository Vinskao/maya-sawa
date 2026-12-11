from unittest.mock import patch

from maya_sawa.core.config.config import Config
from maya_sawa.people import relationship_context as rc


def test_user_character_maps_sign_in_case_insensitively(monkeypatch):
    monkeypatch.setattr(Config, "QA_USER_CHARACTERS", "tianyikao@gmail.com:Wavo")
    assert rc.user_character({"preferred_username": "TianYiKao@gmail.com"}) == "Wavo"
    assert rc.user_character({"email": "tianyikao@gmail.com"}) == "Wavo"
    assert rc.user_character({"preferred_username": "someone@x.com"}) is None
    assert rc.user_character(None) is None


def _rels(name):
    return {
        "Maya": [{"name": "Wavo", "label": "同陣營", "love": 30, "lust": 60, "friendship": 10, "hatred": 0},
                 {"name": "Kyu", "label": "同部門", "friendship": 50}],
        "Wavo": [{"name": "Maya", "label": "同陣營", "love": 70}],
        "Kyu": [],
    }.get(name, [])


def test_context_names_the_user_and_both_relationship_directions():
    with patch.object(rc, "fetch_relationships", side_effect=_rels):
        text = rc.build_context("Maya", "how is Kyu?", ["Maya", "Wavo", "Kyu"], "Wavo", "稱號：Boss")
    assert "使用者就是 Wavo 本人" in text and "稱號：Boss" in text
    assert "Maya → Wavo：同陣營；love 30、lust 60" in text
    assert "Wavo → Maya" in text and "Maya → Kyu" in text


def test_no_mapping_and_no_names_gives_only_the_conversational_style():
    with patch.object(rc, "fetch_relationships", return_value=[]):
        text = rc.build_context("Maya", "hello", ["Maya", "Wavo"], None)
    assert text == rc.STYLE and "不要列清單" in text and "對話對象" not in text


def test_with_context_prefixes_only_inside_request():
    token = rc.request_context.set("CTX")
    try:
        assert rc.with_context("P") == "CTX\n\nP"
    finally:
        rc.request_context.reset(token)
    assert rc.with_context("P") == "P"

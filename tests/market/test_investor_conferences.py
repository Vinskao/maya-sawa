from datetime import date
from pathlib import Path

from maya_sawa.services import investor_conferences as ic

FIXTURE = Path(__file__).parents[1] / "fixtures" / "mops" / "t100sb02_1_3081_114.html"


def test_parses_every_conference_row_with_dates_and_decks():
    rows = ic.parse_history(FIXTURE.read_text(encoding="utf-8"))
    assert len(rows) >= 7
    first = rows[0]
    assert first["code"] == "3081"
    assert first["heldOn"] == date(2025, 1, 7)
    assert first["time"] == "09:30"
    assert first["deckZh"] == "308120250103M001.pdf"
    assert first["deckEn"] == "308120250103E001.pdf"
    quarterly = next(r for r in rows if r["heldOn"] == date(2025, 1, 22))
    assert "2024年第4季營運概況" in quarterly["summary"]


def test_summary_drops_meeting_links_codes_and_passwords():
    text = "本公司受邀參加凱基證券所舉辦之線上法人說明會，說明本公司2024年第4季營運概況。法說會網址:https://kgitw.webex.com/x，活動碼: 2517 044 8008，活動密碼: 3081，本會議將以中文進行。"
    cleaned = ic.public_summary(text)
    assert "2024年第4季營運概況" in cleaned
    assert "http" not in cleaned and "密碼" not in cleaned and "活動碼" not in cleaned and "2517" not in cleaned


def test_roc_dates_and_deck_urls():
    assert ic.roc_date("114/01/22") == date(2025, 1, 22)
    assert ic.roc_date("bad") is None
    assert ic.deck_url("308120250122M002.pdf") == "https://mopsov.twse.com.tw/nas/STR/308120250122M002.pdf"
    assert ic.deck_url("../etc/passwd") is None


def test_quarterly_calls_are_recognised():
    assert ic.is_results_call("說明本公司2024年第4季營運概況")
    assert ic.is_results_call("說明本公司115年第三季營運成果")
    assert not ic.is_results_call("受邀參加投資人會議，說明本公司營運概況。")


def test_latest_for_prefers_a_summarised_call_and_reports_it_plainly():
    rows = [
        {"code": "3081", "heldOn": date(2026, 11, 6), "summary": "說明本公司營運概況", "keyPoints": None, "resultsCall": False},
        {"code": "3081", "heldOn": date(2026, 10, 30), "summary": "說明本公司第3季營運概況", "keyPoints": "營收季增 25%；800G 出貨放量", "resultsCall": True},
    ]
    picked = ic.pick_reference(rows)
    assert picked["heldOn"] == date(2026, 10, 30)
    assert ic.reference_line(picked) == "2026-10-30 法說（季度營運說明）：營收季增 25%；800G 出貨放量"
    assert ic.pick_reference([]) is None


def test_summary_prompt_keeps_the_model_to_the_deck():
    prompt = ic.deck_prompt("3081", "聯亞", date(2026, 10, 30))
    assert "只根據這份簡報" in prompt
    assert "不要推測" in prompt
    assert "3081 聯亞" in prompt


def test_api_returns_conferences_and_the_one_to_cite(monkeypatch):
    import asyncio
    from maya_sawa.api import market
    from maya_sawa.databases import investor_conference_db as module

    rows = [
        {"code": "3081", "name": "聯亞", "heldOn": date(2099, 1, 1), "time": "14:00", "place": "台北", "summary": "營運概況",
         "resultsCall": False, "deckZh": None, "deckEn": None, "keyPoints": None, "summarisedAt": None},
        {"code": "3081", "name": "聯亞", "heldOn": date(2026, 10, 30), "time": "14:00", "place": "線上", "summary": "第3季營運概況",
         "resultsCall": True, "deckZh": "308120261030M001.pdf", "deckEn": None, "keyPoints": "・營收季增", "summarisedAt": None},
    ]
    monkeypatch.setattr(module.investor_conference_db, "for_code", lambda code, limit: rows)
    result = asyncio.run(market.get_investor_conferences("3081"))
    assert result["conferences"][0]["upcoming"] is True
    assert result["reference"]["heldOn"] == "2026-10-30"
    assert result["reference"]["deckUrl"].endswith("308120261030M001.pdf")
    assert result["reference"]["line"].startswith("2026-10-30 法說（季度營運說明）")

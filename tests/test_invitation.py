"""The invitation to one daily reading: who speaks, about what, and from which minute (docs/INVITATIONS.md)."""
import json
from pathlib import Path

import pytest

from maya_sawa.services import invitation

EPISODES = {row["day"]: row for row in json.loads((Path(__file__).parent / "fixtures" / "daily_readings.json").read_text(encoding="utf-8"))}


def of(day="2026-12-24", **changes):
    row = {**EPISODES[day], **changes}
    return invitation.build(row, row.get("recording"))


def test_a_real_episode_names_only_the_researchers_who_speak_and_their_own_subject():
    found = of()
    assert found["day"] == "2026-12-24" and found["title"] == "融資追繳升溫，聯亞與網通看庫存變現"
    assert [(s["id"], s["name"], s["role"]) for s in found["speakers"]] == [
        ("maya", "Maya", "基金經理人"), ("chin", "陳子晴", "總經研究員"), ("uiobbeci", "Uiobbeci", "產業研究員")]
    # Process labels (新敘事｜, 總經：) are for the writer; a guest reads the subject. Of several subjects the title's own comes first.
    assert [s["topic"] for s in found["speakers"]] == ["台股融資緩衝快用完", "利率沒有再升，也還沒鬆", "聯亞：賣壓比大盤重，關鍵在存貨"]
    assert found["seconds"] == 401


def test_the_programme_follows_the_recording():
    programme = of()["programme"]
    assert [(part["at"], part["speaker"], part["topic"]) for part in programme] == [
        (0, "maya", "台股融資緩衝快用完"), (73, "chin", "利率沒有再升，也還沒鬆"),
        (124, "uiobbeci", "聯亞：賣壓比大盤重，關鍵在存貨"), (376, "maya", "結語")]
    assert programme[2]["also"] == ["半導體", "網通", "大銀微系統與力旺", "中華資安", "達發", "電源"] and programme[0]["also"] == []


def test_assistants_who_speak_are_on_it_under_their_own_name():
    """2026-12-29, the first episode with assistants: the invitation showed the three seniors only."""
    row = EPISODES["2026-12-24"]
    speakers = ["maya"] * 3 + ["shuan", "chin"] + ["doire"] * 4 + ["uiobbeci"] * 3 + ["maya"]
    found = invitation.build({**row, "speakers": speakers}, {**row["recording"], "voice": "cast:maya@0.0,shuan@60.0,chin@90.0,doire@124.0,uiobbeci@300.0,maya@376.0"})
    assert [(one["name"], one["role"]) for one in found["speakers"]] == [
        ("Maya", "基金經理人"), ("Shuan", "美股總經研究助理"), ("陳子晴", "總經研究員"), ("Doire", "台股產業研究助理"), ("Uiobbeci", "產業研究員")]
    assert [(part["at"], part["speaker"]) for part in found["programme"]] == [(0, "maya"), (60, "shuan"), (90, "chin"), (124, "doire"), (300, "uiobbeci"), (376, "maya")]
    assert set(invitation.FIELDS) == set(invitation.ROLES) and len(invitation.ROLES) == 7


def test_an_opening_without_its_own_heading_is_still_on_the_programme():
    """2026-12-25: the first heading went to the second speaker, so the programme began at 0:34 and Maya's opening was missing."""
    assert [(part["at"], part["speaker"], part["topic"]) for part in of("2026-12-25")["programme"]] == [
        (0, "maya", "開場"), (34, "chin", "反彈減輕追繳壓力"), (50, "uiobbeci", "聯亞與網通股出現分歧"), (183, "maya", "結語")]


@pytest.mark.parametrize("day, changes", [("2026-12-24", {}), ("2026-12-25", {}), ("2026-12-25", {"reading": None}), ("2026-12-25", {"recording": None}),
                                          ("2026-12-25", {"reading": "## 個股：聯亞的庫存與毛利率\n\n聯亞在大盤反彈時繼續下跌。"})])
def test_everyone_with_a_picture_has_a_line_before_the_closing(day, changes):
    found = of(day, **changes)
    assert {part["speaker"] for part in found["programme"] if part["topic"] != invitation.CLOSING} == {person["id"] for person in found["speakers"]}


def test_without_a_finished_recording_there_are_no_times():
    found = of(recording=None)
    assert found["seconds"] is None and [part["at"] for part in found["programme"]] == [None] * 4
    # A recording whose turns are not the script's (made before a rewrite) must not put wrong minutes on the card.
    other = of(recording={**EPISODES["2026-12-24"]["recording"], "voice": "cast:maya@0.0,chin@70.0"})
    assert other["seconds"] == 401 and all(part["at"] is None for part in other["programme"])


def test_one_researcher_alone_is_a_programme_too():
    found = of(content="第一段在講利率。\n\n第二段還是利率。", speakers=["chin", "chin"], reading="開場。\n\n## 總經：利率\n\n第二段還是利率。",
               recording={"voice": "zh-TW-HsiaoChenNeural", "size": 60000, "revision": 1, "createdAt": "2026-12-24T02:15:00+00:00"})
    assert [s["id"] for s in found["speakers"]] == ["chin"] and found["programme"][0]["at"] == 0 and found["speakers"][0]["topic"] == "利率"


def test_a_single_speaker_gets_a_programme_line_per_subject():
    found = of(speakers=["uiobbeci"] * 13, recording={"voice": "zh-CN-Xiaoxiao2", "size": 2405324})
    assert [part["at"] for part in found["programme"]] == [0] + [None] * 8
    assert found["programme"][3]["topic"] == "聯亞：賣壓比大盤重，關鍵在存貨" and all(part["also"] == [] for part in found["programme"])


def test_headings_about_our_own_holdings_never_reach_an_invitation():
    reading = "開場。\n\n## 個股：其他持股\n\n聯亞的存貨變多。\n\n## 其餘持股\n\n聯亞的存貨變多。\n\n## 個股：聯亞的存貨\n\n聯亞的存貨變多。"
    found = of(content="聯亞的存貨變多。\n\n聯亞的存貨變多。", speakers=["uiobbeci", "uiobbeci"], reading=reading, recording=None)
    assert "持股" not in json.dumps(found, ensure_ascii=False) and found["speakers"][0]["topic"] == "聯亞的存貨"


@pytest.mark.parametrize("reading", [None, "只有內文，沒有小標。"])
def test_a_day_without_headings_falls_back_to_the_researchers_field(reading):
    found = of(reading=reading)
    assert [s["topic"] for s in found["speakers"]] == ["大盤、槓桿與部位", "利率、通膨與流動性", "產業、營收與存貨"]


def test_episodes_from_before_the_content_decided_who_speaks_have_no_invitation():
    assert of("2026-12-23") is None


def test_the_length_is_said_the_way_people_say_it():
    assert [invitation.clock(n) for n in (0, 73, 376, 3700)] == ["0:00", "1:13", "6:16", "61:40"]
    assert invitation.length(401) == "約 7 分鐘" and invitation.length(20) == "約 1 分鐘" and invitation.length(None) == ""


def test_the_day_is_read_out_with_its_weekday():
    assert invitation.day_name("2026-12-24") == "12月24日（四）"

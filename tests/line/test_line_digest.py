"""What the weekly LINE digest carries: news only, because every friend costs one message of the monthly allowance."""
import json
from datetime import datetime, timedelta, timezone

from maya_sawa.services.line import digest

NOW = datetime(2030, 6, 8, 2, 0, tzinfo=timezone.utc)   # Saturday 10:00 in Taipei


def text(verdict, reader, first="重點：有新證據。"):
    return f"【結論】{verdict}（維持）\n{first}\n\n【給讀者】{reader}\n\n【本輪更新】價格 100"


def stock(code, verdict, reader="營收公布，成長加快。", days=1, before=None, first="重點：有新證據。"):
    history = [{"content": text(before, "舊的。"), "updatedAt": (NOW - timedelta(days=9)).isoformat()}] if before else []
    return {"code": code, "name": f"公司{code}", "content": text(verdict, reader, first), "updatedAt": (NOW - timedelta(days=days)).isoformat(), "history": history}


def test_a_changed_conclusion_comes_first_and_only_three_are_taken():
    picked = digest.pick_stocks([stock("1", "買"), stock("2", "中立", days=2), stock("3", "買", days=6, before="中立"), stock("4", "賣", days=3)], NOW)
    assert [row["code"] for row in picked] == ["3", "1", "2"]
    assert (picked[0]["before"], picked[0]["verdict"], picked[1]["before"]) == ("中立", "買", "")


def test_price_only_updates_old_ones_and_ones_without_a_reader_section_stay_out():
    quiet = stock("1", "買", first="重點：本輪沒有新證據：無新報告。")
    calm = stock("2", "買", reader="公司做散熱。這幾天沒有新消息，接下來看營收。")
    raw = {**stock("4", "買"), "content": "【結論】買\n重點：數字"}
    assert digest.pick_stocks([quiet, calm, stock("3", "買", days=8), raw], NOW) == []
    assert [row["code"] for row in digest.pick_stocks([stock("5", "買", before="中立", first="重點：沒有新證據")], NOW)] == ["5"]


def test_text_is_shortened_by_whole_sentences():
    assert digest.brief("第一句。第二句很長很長。第三句。", 12) == "第一句。第二句很長很長。"
    assert digest.brief("只有一句而且比上限還長很多很多。", 5) == "只有一句而且比上限還長很多很多。"


def comparison(id_, days):
    return {"id": id_, "name": f"組{id_}", "content": json.dumps({"summary": {"zh": f"{id_} 的差異"}}), "updatedAt": (NOW - timedelta(days=days)).isoformat()}


def test_each_industry_comparison_is_sent_once():
    rows = [comparison("A", 3), comparison("B", 1), comparison("OLD", 9), {**comparison("BAD", 0), "content": "x"}]
    assert digest.pick_comparison(rows, set(), NOW)["id"] == "B"
    assert digest.pick_comparison(rows, {"B"}, NOW)["id"] == "A"
    assert digest.pick_comparison(rows, {"A", "B"}, NOW) is None


def test_a_week_without_news_sends_nothing_and_the_macro_note_alone_is_not_news():
    macro = {"content": "總經\n\n【給讀者】殖利率上升。", "updatedAt": NOW.isoformat()}
    assert digest.build([], None, macro, NOW) is None
    whole = digest.build(digest.pick_stocks([stock("1", "買", before="中立"), stock("2", "買")], NOW), {"id": "A", "name": "散熱", "text": "差異"}, macro, NOW)
    for part in ("公司1：中立 → 買", "2 公司2（買）", "同業比較：散熱", "殖利率上升。", "不是投資建議", "06/02–06/08"):
        assert part in whole


def test_unchanged_stocks_are_called_updated_not_new():
    """2026-12-24: the preview said 有新進展 above a figure published two months earlier; only the analysis was from this week."""
    built = digest.build(digest.pick_stocks([stock("1", "買")], NOW), None, None, NOW)
    assert "▍這週更新" in built and "新進展" not in built

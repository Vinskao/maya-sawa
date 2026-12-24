"""The 【給讀者】 paragraph is what strangers see on Facebook, Instagram, Threads, LinkedIn and LINE; nobody edits it before it goes out.

2026-12-25: of 92 pairs of consecutive versions, 60 repeated half or more of their sentences, 22 word for word. Posts told
readers about our own tooling (「市場規模這輪沒有查到可核對的出處，暫不寫」), held up to six figures, and ended with a bare
「接下來看 12 月營收。」. tests/fixtures/reader_posts_2026-12-24.json holds seven of them (already public) with the version before."""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "maya_sawa" / "public_scripts" / "check_analysis_lead.py"
spec = importlib.util.spec_from_file_location("check_analysis_lead", SCRIPT)
lead = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lead)
REAL = json.loads((ROOT / "tests" / "fixtures" / "reader_posts_2026-12-24.json").read_text(encoding="utf-8"))
GUIDE = ROOT / "routines" / "guides" / "reader-post.md"

GOOD = ("營收快翻倍，為什麼做網通設備的啟碁還只給中立？因為貨賣掉了，錢還沒收回來。12/16 公司在兆豐證券論壇說，前三季營收比去年多了四成，"
        "但財報裡庫存大增，本業收進來的現金是負的。下一份季報如果庫存下降、現金流轉正，才有理由往買進移；兩個都沒改善，營收再好看也先不加分。")


def post(reader, first="【結論】中立（維持）"):
    return f"{first}\n重點：11 月營收 164.51 億元、年增 98%，但現金流仍為負，因此維持中立。\n\n【給讀者】{reader}\n\n【本輪更新】收 278.5"


def problems(code, **extra):
    row = REAL[code]
    before = row["previous"] and row["previous"]["content"]
    return " ".join(lead.check_reader(row["now"]["content"], before, "macro" if code == "US" else "stock", **extra))


def test_a_post_with_a_point_a_dated_event_and_a_test_for_the_next_number_passes():
    assert lead.check_reader(post(GOOD)) == []


@pytest.mark.parametrize("code, reasons", [
    ("2330", ("這輪", "暫不寫", "數字")),
    ("1519", ("首版",)),
    ("3529", ("先不談", "站內")),
    ("6285", ("一樣", "站內", "最後一句")),
    ("3491", ("一樣", "站內")),
    ("3443", ("數字", "一樣", "查不到")),
    ("US", ("數字",)),
])
def test_the_real_posts_of_2026_12_24_are_refused_for_what_is_wrong_with_them(code, reasons):
    found = problems(code)
    for reason in reasons:
        assert reason in found, (code, reason, found)


def test_dates_periods_and_product_names_are_not_figures():
    text = "12/16 說 2026 年第 3 季、10 月到 12 月、Q4、2027/1/13、近 3 個交易日、2 奈米、GB10、800G、HBM4、10 年期公債，前三季成長四成。"
    assert lead.figures(text) == []
    assert lead.figures("毛利率 21.5%，營收 5,619 億元，毛利率回到 21.5% 以上") == ["21.5", "5,619"]     # said twice, counted once


def test_the_market_size_sentence_has_its_own_two_figures():
    sized = GOOD.replace("下一份季報", "它所在的網通設備市場一年約 600 億美元，公司占不到 3%。下一份季報")
    assert lead.check_reader(post(sized)) == []
    assert any("數字" in p for p in lead.check_reader(post(sized.replace("不到 3%", "3%，到 2030 年有 900 億美元、每年長 8%"))))


def test_the_ending_must_say_what_result_would_matter():
    bare = GOOD[:GOOD.index("下一份季報")] + "接下來看 12 月營收與現金流。"
    assert any("最後一句" in p for p in lead.check_reader(post(bare)))


def test_trading_volume_compared_with_other_days_is_not_the_volume_ratio():
    assert lead.check_reader(post(GOOD.replace("因為貨賣掉了", "因為貨賣掉了、成交量比上週多"))) == []


def test_a_stock_post_names_a_dated_event_and_a_macro_post_uses_no_code_names():
    assert any("日期" in p for p in lead.check_reader(post(GOOD.replace("12/16 ", "上週"))))
    macro = "借錢買台股的人，離被迫賣股只差一步。大跌之後，整體擔保維持率降到 151.67%，跌破 150% 券商就會要求補錢，跌勢容易自己放大。維持率若守住，賣壓多半會慢慢消化；守不住，看法就會轉為保守。"
    assert lead.check_reader("總經評論\n\n【給讀者】" + macro, kind="macro") == []
    assert any("DGS10" in p for p in lead.check_reader("總經評論\n\n【給讀者】" + macro.replace("大跌之後", "DGS10 升高、台股大跌之後"), kind="macro"))


def test_repetition_is_judged_against_the_previous_post_only():
    before = post(GOOD)
    assert any("一樣" in p for p in lead.check_reader(before, before))
    fresh = ("庫存多不一定是壞事，看它賣不賣得掉。啟碁做網通與衛星通訊設備，12/16 在論壇上說訂單還在增加，所以先把零件買齊。"
             "麻煩的是這些零件用公司自己的現金付，錢已經連兩季流出去，因此仍是中立。若下一季庫存開始減少，代表備的料真的變成營收；反過來就是買太多了。")
    assert lead.check_reader(post(fresh), before) == []
    same_opening = GOOD.split("？")[0] + "？" + fresh.split("。", 1)[1]
    assert any("開頭" in p for p in lead.check_reader(post(same_opening), before))


def test_no_paragraph_means_no_post_and_the_writer_is_told():
    assert any("不會發" in p for p in lead.check_reader("【結論】中立（維持）\n重點：無"))


def test_the_command_line_reads_the_previous_version_from_the_get_response_and_shows_what_will_be_posted(tmp_path):
    body, before = tmp_path / "body.json", tmp_path / "previous.json"
    body.write_text(json.dumps({"model": "m", "content": post(GOOD)}, ensure_ascii=False), encoding="utf-8")
    run = lambda *args: subprocess.run([sys.executable, str(SCRIPT), str(body), *args], capture_output=True, text=True, encoding="utf-8")
    before.write_text(json.dumps({"analysis": None, "history": []}), encoding="utf-8")                            # the first version of a stock
    first = run("--previous", str(before))
    assert first.returncode == 0 and "會發出去的文字" in first.stdout and "庫存下降" in first.stdout, first.stdout
    before.write_text(json.dumps({"analysis": {"content": post(GOOD)}}, ensure_ascii=False), encoding="utf-8")
    again = run("--previous", str(before))
    assert again.returncode == 1 and "一樣" in again.stdout
    assert run("--previous", str(tmp_path / "none.json")).returncode == 0                                       # nothing to compare with
    body.write_text(json.dumps({"content": post(GOOD).split("\n\n【給讀者】")[0]}, ensure_ascii=False), encoding="utf-8")
    assert run().returncode == 1 and run("--kind", "futures").returncode == 0                                   # futures are not posted


def test_the_guide_agrees_with_the_checker_and_its_good_examples_pass():
    text = GUIDE.read_text(encoding="utf-8")
    good = re.findall(r"^- ✓(總經)? (.+)$", text, re.M)
    assert len(good) >= 3 and any(macro for macro, _ in good)
    for macro, example in good:
        content = ("總經評論" if macro else "【結論】中立（維持）") + "\n\n【給讀者】" + example.strip("「」")
        assert lead.check_reader(content, kind="macro" if macro else "stock") == [], example[:40]
    for word in lead.OWN_WORDS_SHOWN:
        assert word in text, word
    assert f"{lead.READER_CHARS[0]} 到 {lead.READER_CHARS[1]} 字" in text
    assert "只學寫法" in text and "不可抄" in text

"""The scheduled routines' instructions live in routines/*.md; each routine's own prompt is a short pointer to its file.

Why: on 2026-11-02 the retired host peoplesystem.tatdvsonorth.com was blocked in the routines' cloud environment while ten
prompts still named it. Updating a routine means re-sending its whole prompt (6-7 KB echoed back twice), so a host change took
ten large edits. With the instructions in the repository a change is one reviewed commit that these tests can check.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted((ROOT / "routines").glob("*.md")) if (ROOT / "routines").is_dir() else []
EXPECTED = {
    "market-us-macro-sonnet.md", "market-taiwan-sonnet.md",
    "weekly-maintenance-frontend.md", "weekly-maintenance-maya-sawa.md", "weekly-maintenance-backend.md",
    "report-claim-extraction.md", "report-finder.md", "maya-daily-fallback.md", "maya-daily-review.md",
    "ai-visibility-fix.md", "ai-visibility-codex.md", "benchmark-claim-extraction.md", "peer-comparison.md",
    "weekly-tech-article.md",
}

GUIDE = re.compile(r"routines/guides/[\w-]+\.md")
DAILY = ("maya-daily-review.md", "maya-daily-fallback.md")
DAILY_GUIDE = "routines/guides/daily-reading.md"


def instructions(name):
    """A routine's file plus every shared guide it tells the routine to read. A rule may live in either place, but a
    guide the file does not name is never read by the routine, so it does not count."""
    text = (ROOT / "routines" / name).read_text(encoding="utf-8")
    return "\n".join([text, *((ROOT / guide).read_text(encoding="utf-8") for guide in sorted(set(GUIDE.findall(text))))])


def chatgpt_prompt():
    """Exactly the text that is pasted into the ChatGPT task, not the notes around it."""
    document = (ROOT / "docs/GPT_DAILY_DRAFT_PROMPT.md").read_text(encoding="utf-8")
    return re.search(r"## 提示全文\n\n```text\n(.*?)\n```", document, re.S)[1]


def chatgpt_instructions():
    """The prompt plus the rules it fetches from the site at the start of every run."""
    prompt = chatgpt_prompt()
    assert "/market/daily-maya/guide" in prompt and "全部照做" in prompt
    return prompt + "\n" + (ROOT / DAILY_GUIDE).read_text(encoding="utf-8")


def test_every_migrated_routine_has_its_instruction_file():
    assert {path.name for path in FILES} == EXPECTED


def test_peer_comparison_works_without_outside_pages_and_does_not_stop_early():
    """2026-12-23: the first run wrote one of thirteen groups; the second stopped at once because company sites cannot be reached from the cloud."""
    text = (ROOT / "routines" / "peer-comparison.md").read_text(encoding="utf-8")
    for rule in ("這一輪要寫滿 4 組", "連不到外部網站", "不要因此停止", "每家公司至少 1 次單獨的搜尋", "回到第 3 節繼續"):
        assert rule in text


def test_peer_comparison_does_not_name_companies_in_english_from_memory():
    """2026-12-23: the PCB group called 6213 (ITEQ) "EMC" and 3167 "Tripod", which are two other listed companies."""
    text = (ROOT / "routines" / "peer-comparison.md").read_text(encoding="utf-8")
    assert "英文公司名不要憑記憶寫" in text and "所有已寫過的分組" in text and "逐家和 `nameEn` 對照" in text


def test_peer_comparison_says_what_the_server_refuses_and_its_examples_pass():
    """2026-12-25: 11 of 13 comparisons used the instruction's own words as a title; the summary is posted as it is."""
    from maya_sawa.services import peer_comparison as peers
    text = (ROOT / "routines" / "peer-comparison.md").read_text(encoding="utf-8")
    for words in peers.EMPTY_TITLES:
        assert f"「{words}」" in text, words
    assert "公開資料沒有說明" in text and f"{peers.SUMMARY_MIN + 20} 到 200 字" in text and "社群貼文" in text
    good = re.findall(r"^- ✓(摘要|標題) 「(.+)」$", text, re.M)
    assert {kind for kind, _ in good} == {"摘要", "標題"}
    for kind, example in good:
        assert peers._text({"zh": example, "en": "x"}, kind, 200 if kind == "摘要" else 40) == [], example
        assert kind == "標題" or len(example) >= peers.SUMMARY_MIN + 20, example
        assert not any(words in example for words in peers.EMPTY_TITLES), example


def test_the_weekly_article_is_written_even_when_the_site_cannot_be_reached_and_passes_the_sites_own_check():
    """2026-12-21: the run stopped at an expired certificate and wrote nothing. The old prompt also asked for a heading the
    site's check refuses (限制與下一步) and never mentioned the flowchart the check requires."""
    text = (ROOT / "routines" / "weekly-tech-article.md").read_text(encoding="utf-8")
    assert "https://tymultiverse.cc/maya-sawa/blog/agent/weekly" in text and "writingGuide.ts" in text
    assert "check_article.mjs" in text and (ROOT / "maya_sawa/public_scripts/check_article.mjs").is_file()
    assert "連不到網站不是停止的理由" in text and "完整 Markdown" in text and "flowchart TD" in text
    order = [text.index(step) for step in ("## 2. 選題", "## 3. 先收集證據", "## 4. 大綱", "## 5. 寫", "## 6. 檢查", "## 7. 發布")]
    assert order == sorted(order)
    headings = re.findall(r"`## ([^`]+)`", text)
    for heading in ("問題", "原理", "流程", "實作", "替代方案", "驗證", "限制", "參考資料", "定義與公式", "算例", "敏感度與反例"):
        assert heading in headings, heading
    assert not any(re.search("下一步|近期|本週|決策", heading) for heading in headings)
    assert "Wavo" in text and "只學寫法" in text


def test_no_instruction_file_names_the_retired_host_except_to_say_it_is_retired():
    """The one allowed mention is a sentence telling the routine not to use it."""
    for path in FILES:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "peoplesystem" in line:
                assert "已棄用" in line and "https://peoplesystem" not in line, f"{path.name}:{number}: {line[:120]}"


def test_api_calls_go_to_the_current_site():
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        assert "https://tymultiverse.cc/maya-sawa/" in text, path.name
        assert not re.search(r"https?://[^\s\"')]*tatdvsonorth", text), path.name


def test_instruction_files_hold_no_secret_and_never_ask_the_routine_to_set_one():
    secret_like = re.compile(r"(?i)(x-market-agent-key\s*[:=]\s*[\"']?[A-Za-z0-9_\-]{20,}|bearer\s+[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9]{20,})")
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        assert not secret_like.search(text), path.name
        assert "-H \"X-Market-Agent-Key" not in text and "-H 'X-Market-Agent-Key" not in text, path.name


def test_the_files_that_write_say_the_proxy_adds_the_key_for_the_current_host():
    for name in ("market-us-macro-sonnet.md", "market-taiwan-sonnet.md",
                 "report-claim-extraction.md"):
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        assert "tymultiverse.cc/maya-sawa/" in text and ("network secret" in text or "代理" in text), name


def test_market_analysis_routines_check_the_opening_200_characters_before_every_save():
    """2026-11-03: the opening 200 characters become the Threads post, so they lead with the new evidence, not price action."""
    for name in ("market-us-macro-sonnet.md", "market-taiwan-sonnet.md"):
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        assert "check_analysis_lead.py" in text and "前 200 字" in text, name
        script_at, put_at = text.index("check_analysis_lead.py"), text.index("curl -sS -X PUT")
        assert text.index("前 200 字") < put_at or script_at < put_at + 2000, name
    assert (ROOT / "maya_sawa" / "public_scripts" / "check_analysis_lead.py").is_file()


MARKET = ("market-us-macro-sonnet.md", "market-taiwan-sonnet.md")


def test_the_public_paragraph_has_one_rule_set_shared_by_the_market_routines():
    """2026-12-25: the rules stood in four files as dated patches; one said "every round rewrite it", another "keep the previous text"."""
    saving = set()
    for name in MARKET:
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        section = text.split("## 4. 儲存")[1].split("\n## ")[0]
        assert "routines/guides/reader-post.md" in section and "--previous previous.json" in section, name
        assert "背書事件（硬性" not in text and "市場規模（硬性" not in text and "總經貼文（硬性" not in text and "X-Market-Agent-Key" not in section, name
        saving.add(re.sub(r"Claude (?:Sonnet|Opus) 5\.5（排程：[^）]+）|\{(?:type|macro\|stock|macro\|stock\|crypto)\}", "…", section))
        if "其餘段落沿用前版原文" in text:
            assert "【給讀者】除外" in text, name
        assert "/market/conferences/{code}" in instructions(name) and "/market/dashboard/market-sizes/{market-id}" in instructions(name)
    assert len(saving) == 1, "the market files must save in the same way"


def test_the_usage_report_step_is_kept_where_a_routine_had_one():
    for name in ("market-us-macro-sonnet.md", "market-taiwan-sonnet.md",
                 "report-claim-extraction.md"):
        assert "report_routine_usage.py" in (ROOT / "routines" / name).read_text(encoding="utf-8"), name


def test_the_us_routine_backfills_crypto_market_size_before_stock_selection():
    for shift in ("sonnet",):
        text = (ROOT / "routines" / f"market-us-macro-{shift}.md").read_text(encoding="utf-8")
        step = text.split("## 1.1 加密貨幣市場規模")[1].split("\n## ")[0]
        assert text.index("## 1.1 加密貨幣市場規模") < text.index("## 3. 美國持股")
        for required in ("automatic.positions", "market=CRYPTO", "productType=crypto", "BTC-CRYPTO", "global-crypto-market-cap", "CoinGecko", "sourceDate", "回讀"):
            assert required in step, (shift, required)


def test_daily_fallback_routine_skips_when_today_is_already_approved_and_self_reviews_before_approving():
    text = (ROOT / "routines" / "maya-daily-fallback.md").read_text(encoding="utf-8")
    assert text.index("已有 day == D 的已核准稿") < text.index("POST /market/daily-maya/proposals")
    assert "備援自審" in text and "嚴格審稿" in text and "不得核准" in text
    assert "PushNotification" in text and "/market/audio" in text


def test_daily_reading_routines_ask_for_a_reader_version_beside_the_speech_script():
    """2026-11-11: the speech script is one glued block on a page, so every draft also carries a laid-out reading version."""
    for name in DAILY:
        text = instructions(name)
        assert "reading" in text and "閱讀版" in text and "## 小標" in text, name
    fallback = (ROOT / "routines" / "maya-daily-fallback.md").read_text(encoding="utf-8")
    assert '"reading":' in fallback
    draft = chatgpt_prompt()
    assert '"reading"' in draft and "閱讀版" in draft and '"title"' in draft


def test_market_routines_create_a_missing_research_map_and_cover_overseas_holdings():
    """2026-11-11: 6834-JP had an AI analysis but no research map: no routine was told to create a missing one,
    the Taiwan routine declared Japan and Korea out of scope, and the US routine was forbidden to write maps."""
    for name in ("market-taiwan-sonnet.md",):
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        assert "日本、韓國、美國標的與總經評論不在本例程範圍" not in text, name
        assert "6857-JP" in text and "000660-KR" in text, name
        assert "沒有研究圖" in text and "research-guide.md" in text, name
    for name in ("market-us-macro-sonnet.md",):
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        assert "排程不能寫" not in text, name
        assert "沒有研究圖" in text and "research-guide.md" in text, name


def test_benchmark_outlook_is_written_by_the_us_routine_and_read_by_every_analysis_and_daily_reading():
    """2026-11-11: the benchmark sets the year's AI long-term outlook; short-term analyses read their data against it."""
    writer = (ROOT / "routines" / "market-us-macro-sonnet.md").read_text(encoding="utf-8")
    assert "年度 AI 長線格局" in writer and "productType=outlook" in writer and "benchmark/versions" in writer
    assert "check_outlook" in writer or "【年度格局】" in writer
    for name in ("market-taiwan-sonnet.md",):
        assert "不得寫入年度格局" in (ROOT / "routines" / name).read_text(encoding="utf-8"), name
    readers = ["market-us-macro-sonnet.md", "market-taiwan-sonnet.md", *DAILY]
    for name in readers:
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        assert "analysis/AI?productType=outlook" in text and "長線格局對照" in text, name
    for name in DAILY:
        assert "outlook:AI:" in instructions(name), name
    draft = chatgpt_prompt()
    assert "productType=outlook" in draft and "outlook:AI:" in draft and "長線格局對照" in draft


def test_holding_signal_workflow_reaches_the_taiwan_routine_and_all_daily_roles():
    market = [p for p in FILES if p.name.startswith("market-")]
    prompts = {path.name: path.read_text(encoding="utf-8") for path in market}
    prompts |= {name: instructions(name) for name in DAILY} | {"ChatGPT": chatgpt_instructions()}
    for name, prompt in prompts.items():
        for signal in ("利空不跌", "利多不漲", "次一交易日", "相對大盤", "箱型", "爆量", "第三個交易日", "研究報告"):
            assert signal in prompt, (name, signal)
    for path in market:
        prompt = path.read_text(encoding="utf-8")
        assert prompt.index("利空不跌") < prompt.index("## 4. 儲存")


def test_all_stock_writers_include_company_peer_and_market_evidence():
    for path in FILES:
        if path.name.startswith("market-"):
            before_save = path.read_text(encoding="utf-8").split("## 4. 儲存")[0]
            for label in ("【個股綜合判讀】", "公司營收與獲利", "同業營收與獲利", "內部人申報"):
                assert label in before_save, (path.name, label)


def test_taiwan_stock_writers_require_daily_streaks_for_cash_and_futures():
    for path in FILES:
        if path.name.startswith("market-taiwan-"):
            before_save = path.read_text(encoding="utf-8").split("## 4. 儲存")[0]
            for item in ("連續跑贏／跑輸", "TAIEX", "臺股期貨 TX", "不受選題門檻限制"):
                assert item in before_save, (path.name, item)


def test_market_writers_track_revenue_deceleration_and_post_news_underperformance():
    for path in FILES:
        if path.name.startswith("market-"):
            body = path.read_text(encoding="utf-8").split("## 4. 儲存")[0]
            assert "營收成長連續放緩" in body, path.name
            assert "重大利多後連續跑輸" in body and "不以三個交易日結束" in body, path.name


def test_taiwan_streaks_name_reachable_benchmark_data_and_roll_breaks():
    # The site stores no TAIEX index history, and /dashboard/history/TXF splices front months without the contract month.
    for path in FILES:
        if path.name.startswith("market-taiwan-"):
            before_save = path.read_text(encoding="utf-8").split("## 4. 儲存")[0]
            for item in ("rwd/zh/TAIEX/MI_5MINS_HIST", "/maya-sawa/market/dashboard/relative/{code}", "streakDays", "/maya-sawa/market/signal-events", "tx-settlements?month=YYYYMM", "divergingDays", "/maya-sawa/market/dashboard/history/TXF", "近月接續", "換月日",
                         "不得以 TXF 近月接續序列代替"):
                assert item in before_save, (path.name, item)
    skill = (ROOT / "skills" / "stock-signal-analysis" / "SKILL.md").read_text(encoding="utf-8")
    assert "近月接續" in skill and "relative_strength" in skill


def test_daily_reading_prompts_want_cause_and_effect_not_not_yet_obtained():
    """2026-12-01: every reading said 'the conference is today, content not yet obtained'. Past events get cause and
    effect; future ones one line; the 'not yet obtained' phrasing is banned and the reviewer rejects it."""
    for text in [*map(instructions, DAILY), chatgpt_instructions()]:
        assert "要講因果" in text and "一句話提醒" in text
        assert "內容尚未取得」，並說明" not in text  # the old instruction to write it
        assert "禁止**在稿中寫「內容尚未取得」" in text
    assert "也 rejected" in (ROOT / "routines" / "maya-daily-review.md").read_text(encoding="utf-8")


def test_the_rewrite_reuses_the_rejected_gpt_draft_and_the_reviewer_says_which_parts_to_keep():
    """2026-12-01: a rejection must not throw the whole GPT draft away. The fallback reads the rejected draft through the
    API and keeps what was fine; the reviewer's note says, paragraph by paragraph, what to keep and what to change."""
    fallback = (ROOT / "routines" / "maya-daily-fallback.md").read_text(encoding="utf-8")
    assert "proposals?status=rejected&day=D" in fallback and "底稿" in fallback and "不要從零重寫" in fallback
    assert "免檢" in fallback  # reused sentences are still fully re-checked
    review = (ROOT / "routines" / "maya-daily-review.md").read_text(encoding="utf-8")
    assert "可保留：第幾段" in review and "需修改：第幾段" in review


def test_the_daily_reading_has_one_rule_set_instead_of_patches_that_overrule_each_other():
    """2026-12-25: three prompts had grown dated sections "overriding the text above"; writer, reviewer and ChatGPT each
    followed a different mix, and ChatGPT's hand-pasted copy never got the later ones."""
    for name in DAILY:
        assert DAILY_GUIDE in (ROOT / "routines" / name).read_text(encoding="utf-8"), name
    for text in [*map(instructions, DAILY), chatgpt_prompt()]:
        assert "優先於上" not in text and "與上文不衝突" not in text
        assert not re.search(r"^【20\d\d-", text, re.M)


def test_the_chatgpt_prompt_names_what_its_drafts_were_rejected_for():
    """The ten reasons of 12-20 to 12-24, in the pasted text itself: they still work when the rules cannot be fetched."""
    prompt = chatgpt_prompt()
    for rule in ("每段最多兩個數字", "## 總經", "## 個股", "## 結語", "淨流動性", "numbers", "海外股票", "不說是持股", "相對大盤", "有沒有爆量",
                 "不唸 T 編號", "夜盤", "流水帳", "不要問候", "422", "全部改完", "不要暫停"):
        assert rule in prompt, rule
    assert len(prompt) <= 2600  # the length the form is known to accept


def test_the_daily_rules_say_the_same_as_the_checks_on_the_server():
    from maya_sawa.services import daily_maya_editorial, daily_maya_glossary, daily_maya_reading
    from maya_sawa.services.daily_maya_speech import validate_spoken_transcript

    guide = (ROOT / DAILY_GUIDE).read_text(encoding="utf-8")
    assert daily_maya_reading.FAREWELL in guide and daily_maya_reading.FAREWELL in chatgpt_prompt()
    for term in daily_maya_glossary.GLOSSARY:
        assert term in guide, term
    assert daily_maya_editorial.MAX_SPOKEN_DECIMALS == 3 and "帶小數的數字超過三個" in guide
    assert daily_maya_reading.MIN_HEADINGS == 2 and "至少兩個單獨一行的 `## 小標`" in guide
    assert daily_maya_reading.MAX_PARAGRAPH_LENGTH == 600 and "六百字內" in guide
    # The model copies the examples, so the good ones have to pass what the server refuses and the recital has to fail.
    good = [line[4:] for line in guide.splitlines() if line.startswith("- ✓ ")]
    bad = [line[4:] for line in guide.splitlines() if line.startswith("- ✗ ")]
    assert len(good) >= 4 and len(good) == len(bad)
    for example in good:
        validate_spoken_transcript(example)
        assert daily_maya_editorial.number_recitals(example) == [], example
        assert daily_maya_glossary.missing_explanations(example) == [], example
    assert daily_maya_editorial.number_recitals(bad[0])


def test_taiwan_shifts_use_shared_chip_rules_before_saving_and_in_telegram():
    guide = ROOT / "routines/guides/taiwan-stock-chips.md"
    rules = guide.read_text(encoding="utf-8")
    for evidence in ("view=daily", "view=ownership", "5 個交易日", "20 個交易日",
                     "融資使用率", "1,000,001 股以上", "不得相加", "下一交易日",
                     "至少 0.5 個百分點", "至少 1.0 個百分點", "今日無籌碼深讀",
                     "stock-chip-search", "每檔最多五行", "無資料", "至少 100 張且至少 10%",
                     "降至 0–9 張", "融資槓桿降溫"):
        assert evidence in rules
    for shift in ("sonnet",):
        text = (ROOT / "routines" / f"market-taiwan-{shift}.md").read_text(encoding="utf-8")
        before_save = text.split("## 4. 儲存")[0]
        notify = text.split("## 8. 通知本人")[1].split("\n## ")[0]
        guide_path = guide.relative_to(ROOT).as_posix()
        assert guide_path in before_save
        assert "每日個股報告的 Gemini 複核" in before_save
        assert "evidence" in before_save and "Gemini 未取得" in before_save
        assert "個股籌碼深讀" in notify and "最多兩檔" in notify and "2800" in notify
        assert guide_path in notify
        assert "先列融資餘額、20 日變化和使用率，再列融券餘額" in notify
        assert "法人或股權有重要變化才補" in notify and "900 字元內" in notify
        assert "八行內" not in notify and "每輪最多送一則" in notify


def test_writer_reviewer_and_gpt_draft_share_one_division_of_work():
    """2026-12-24: top-down is Maya's, macro is Chin's, industries are Uiobbeci's; each paragraph belongs to one of them."""
    for text in [*map(instructions, DAILY), chatgpt_prompt()]:
        assert "每一段只屬於一個人" in text and "speakers" in text
        assert "Maya 只念日文" not in text


def test_every_address_in_the_instructions_exists():
    """2026-12-25: the daily reading was told to read /market/macro/nodes, which answers 404, and nothing noticed."""
    from maya_sawa.main import app

    served = [re.sub(r"\{[^}]+\}", "[^/]+", path) for path in app.openapi()["paths"] if "/market" in path]
    served += [re.sub(r"\{[^}]+\}", "[^/]+", route.path) for route in app.routes if "/market" in getattr(route, "path", "")]
    assert len(served) > 50
    named = {}
    for file in [*ROOT.glob("routines/**/*.md"), ROOT / "docs/GPT_DAILY_DRAFT_PROMPT.md"]:
        text = re.sub(r"\{[^{}\n]*\}", "{id}", file.read_text(encoding="utf-8"))
        # /api/market/… is the website's own address, not this service's.
        for path in re.findall(r"(?<!/api)/market/[\w\-/{}.]*[\w}]", text, re.ASCII):
            if path != "/market/X":  # the placeholder the instructions use to explain the address
                named.setdefault(path, set()).add(file.name)
    missing = {path: sorted(files) for path, files in named.items()
               if not any(re.fullmatch(f"(/maya-sawa)?{pattern}", path) for pattern in served)}
    assert missing == {}


def test_each_market_analysis_is_one_routine_that_never_hands_its_day_to_a_twin():
    """2026-12-25: both twins ran Sonnet, so taking turns only opened a second session that stopped at once. What only the
    Opus twin did moved here, at its old pace of about every third run; the annual reports have their own 19:30 routine."""
    assert not list((ROOT / "routines").glob("*-opus.md"))
    for name in MARKET:
        text = (ROOT / "routines" / name).read_text(encoding="utf-8")
        assert "輪班" not in text and "routine_turn" not in text and "Opus" not in text, name
        benchmark = text.split("## 8.5 ")[1].split("\n## ")[0]
        assert "週二與週五" in benchmark.splitlines()[0], name
    us = (ROOT / "routines" / "market-us-macro-sonnet.md").read_text(encoding="utf-8")
    outlook = us.split("## 1.5 ")[1].split("\n## ")[0]
    assert "未滿 3 天" in outlook
    assert "claim-proposals" not in us


def test_the_daily_reading_checks_every_assistants_field():
    # 2026-12-28: the four assistants were in the analysis routines but not in the daily reading
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    guide = (root / DAILY_GUIDE).read_text(encoding="utf-8")
    for one in json.loads((root / "config/market-presenters.json").read_text(encoding="utf-8"))["assistants"]:
        assert f"| `{one['id']}` | {one['name']}，{one['role']} |" in guide
    assert "後面一定要有所屬研究員統整的一段" in guide

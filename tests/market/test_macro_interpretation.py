from datetime import date, datetime, timezone

from maya_sawa.services import macro_interpretation as mi


def _series(series_id, values):
    """BLS API shape: newest first, periods M01..M12."""
    rows = [{"year": period[:4], "period": "M" + period[5:], "value": str(value)} for period, value in values.items()]
    return {"seriesID": series_id, "data": sorted(rows, key=lambda r: (r["year"], r["period"]), reverse=True)}


def _payload(*series):
    return {"status": "REQUEST_SUCCEEDED", "Results": {"series": list(series)}}


def test_jobs_facts_show_revisions_sectors_participation_and_wages():
    before = _payload(
        _series("CES0000000001", {"2026-08": 159_000, "2026-09": 159_100, "2026-10": 159_265}),
    )
    after = _payload(
        _series("CES0000000001", {"2026-08": 159_000, "2026-09": 159_050, "2026-10": 159_194, "2026-11": 159_188}),
        _series("CES3000000001", {"2026-10": 12_900, "2026-11": 12_913}),
        _series("CES4300000001", {"2026-10": 6_700, "2026-11": 6_687}),
        _series("LNS14000000", {"2026-10": 4.1, "2026-11": 4.0}),
        _series("LNS11300000", {"2026-10": 61.9, "2026-11": 61.8}),
        _series("LNS12032194", {"2026-10": 4_800, "2026-11": 4_416}),
        _series("CES0500000003", {"2025-10": 35.00, "2025-11": 35.10, "2026-10": 36.12, "2026-11": 36.15}),
    )

    facts = mi.jobs_facts(after, before)
    text = "\n".join(facts)

    assert facts[0] == "非農就業（2026-11）：-6 千人"
    assert "2026-10 由 +165 千人修正為 +144 千人（-21）" in text
    assert "2026-09 由 +100 千人修正為 +50 千人（-50）" in text
    assert "前兩月合計修正 -71 千人" in text
    assert "製造業 +13 千人" in text
    assert "運輸倉儲 -13 千人" in text
    assert "失業率 4.0%（前值 4.1%）" in text
    assert "勞動參與率 61.8%（前值 61.9%）" in text
    assert "因經濟原因兼職 4,416 千人（月減 384 千人）" in text
    assert "平均時薪年增 3.0%（前值 3.2%）" in text


def test_jobs_facts_without_baseline_skip_revisions():
    after = _payload(_series("CES0000000001", {"2026-10": 159_194, "2026-11": 159_188}))
    text = "\n".join(mi.jobs_facts(after, None))
    assert "修正" not in text
    assert "非農就業（2026-11）：-6 千人" in text


def test_cpi_facts_show_headline_core_and_components():
    after = _payload(
        _series("CUUR0000SA0", {"2025-10": 300.0, "2025-11": 300.0, "2026-10": 309.0, "2026-11": 309.3}),
        _series("CUSR0000SA0", {"2026-10": 310.0, "2026-11": 310.62}),
        _series("CUUR0000SA0L1E", {"2025-10": 320.0, "2025-11": 320.0, "2026-10": 329.6, "2026-11": 329.92}),
        _series("CUSR0000SA0L1E", {"2026-10": 330.0, "2026-11": 330.99}),
        _series("CUSR0000SAH1", {"2026-10": 400.0, "2026-11": 401.6}),
        _series("CUSR0000SA0E", {"2026-10": 280.0, "2026-11": 277.2}),
    )
    text = "\n".join(mi.cpi_facts(after))
    assert "CPI 年增 3.1%（前值 3.0%）" in text
    assert "季調月增 0.2%" in text
    assert "核心 CPI 年增 3.1%（前值 3.0%），季調月增 0.3%" in text
    assert "住房 +0.4%" in text
    assert "能源 -1.0%" in text


def test_market_reaction_reads_intraday_change_against_previous_close():
    chart = {"chart": {"result": [{"meta": {"regularMarketPrice": 6050.0, "chartPreviousClose": 6000.0}}]}}
    assert mi.reaction_line("標普期貨", chart) == "標普期貨 6,050.00（+0.83%）"
    yields = {"chart": {"result": [{"meta": {"regularMarketPrice": 4.10, "chartPreviousClose": 4.18}}]}}
    assert mi.reaction_line("美10年債殖利率", yields, rate=True) == "美10年債殖利率 4.10%（-8.0 bp）"
    assert mi.reaction_line("x", {"chart": {"result": [{"meta": {}}]}}) is None


def test_consensus_for_picks_todays_row_of_the_same_release():
    now = datetime(2026, 12, 4, 13, 35, tzinfo=timezone.utc)
    events = [
        {"groupId": "employment", "title": "Nonfarm", "scheduledDate": date(2026, 12, 4), "scheduledAt": None, "consensusValue": "90K"},
        {"groupId": "cpi", "title": "CPI", "scheduledDate": date(2026, 12, 10), "scheduledAt": None, "consensusValue": "3.1%"},
    ]
    assert mi.consensus_for("jobs", events, now) == "90K"
    assert mi.consensus_for("cpi", events, now) is None


def test_prompt_asks_for_the_two_part_reading_and_forbids_inventing_numbers():
    prompt = mi.interpretation_prompt("jobs", ["非農就業（2026-11）：-6 千人"], "90K", ["標普期貨 6,050.00（+0.83%）"],
                                      "已排定事件：\n- 12/10 美國 FOMC 利率決策", datetime(2026, 12, 4, 13, 35, tzinfo=timezone.utc))
    assert "一、數據本身代表什麼" in prompt
    assert "二、對下次 Fed 利率會議與今晚美股的啟示" in prompt
    assert "隱藏風險" in prompt
    assert "市場預期：90K" in prompt
    assert "非農就業（2026-11）：-6 千人" in prompt
    assert "不要編造" in prompt


def test_interpretation_is_sent_once_per_release():
    sent = []

    class Store:
        seen = set()
        def record(self, key, day, value):
            if key in self.seen:
                return False
            self.seen.add(key)
            return True
        def release(self, key, day):
            self.seen.discard(key)

    store = Store()
    send = lambda kind, title, body: sent.append((kind, title, body)) or {"sent": True}
    assert mi.deliver(store, "jobs", "2026-11", "解讀內容", send=send, history=lambda t, b: None)
    assert not mi.deliver(store, "jobs", "2026-11", "解讀內容", send=send, history=lambda t, b: None)
    assert sent == [("news", "📊 美國就業報告解讀（2026-11）", "解讀內容")]


def test_policy_facts_state_the_current_range_and_the_last_move():
    hist = lambda pairs: [{"period": p, "value": v} for p, v in pairs]
    indicators = [
        {"code": "DFEDTARL", "history": hist([("2026-09-17", "4"), ("2026-09-18", "3.75"), ("2026-12-03", "3.75")])},
        {"code": "DFEDTARU", "history": hist([("2026-09-17", "4.25"), ("2026-09-18", "4"), ("2026-12-03", "4")])},
        {"code": "DGS2", "history": hist([("2026-12-03", "4.86")])},
        {"code": "DGS10", "history": hist([("2026-12-03", "5.08")])},
        {"code": "T10YIE", "history": hist([("2026-12-03", "2.41")])},
    ]
    text = "\n".join(mi.policy_facts(indicators))
    assert "聯邦基金利率目標區間 3.75%–4.00%" in text
    assert "上次調整：2026-09-18 降息 25 bp（由 4.00%–4.25%）" in text
    assert "美 2 年債 4.86%、10 年債 5.08%（2026-12-03）" in text
    assert "10 年平衡通膨率 2.41%" in text
    assert mi.policy_facts([]) == []


def test_prompt_ties_the_fed_direction_to_the_policy_facts():
    prompt = mi.interpretation_prompt("jobs", ["x"], None, [], "", datetime(2026, 12, 4, 13, 35, tzinfo=timezone.utc),
                                      policy=["聯邦基金利率目標區間 3.75%–4.00%"])
    assert "政策背景（本站總經資料）" in prompt
    assert "聯邦基金利率目標區間 3.75%–4.00%" in prompt
    assert "升息或降息的方向只能依政策背景" in prompt

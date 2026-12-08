"""2026-12-07: 穩懋 (3105, a watched name) published October self-reported earnings at 15:09. The daily Taiwan run failed
(maya-sawa was down during the node upgrade) and the 08:00 digest folded the announcement into Gemini theme lines, so the
owner never saw it. These tests pin the three fixes."""
import asyncio
from datetime import date, datetime, timedelta, timezone

from maya_sawa.services import watchlist_disclosures as wd

TPE = timezone(timedelta(hours=8))
STOCK = {"code": "3105", "name": "穩懋", "kind": "公告", "title": "本公司因股價達注意交易資訊標準，公布自結損益",
         "detail": "1.事實發生日:115/12/07 2.10月稅後淨利8.46億元，EPS2.00元", "published": datetime(2026, 12, 7, 15, 9, tzinfo=TPE),
         "link": "https://mops.twse.com.tw/"}
ROUTINE = {**STOCK, "code": "2301", "name": "光寶科", "title": "公告本公司董事會決議發放股利", "detail": ""}
NEWS = {**STOCK, "kind": "新聞", "title": "穩懋漲停"}


class Store:
    def __init__(self):
        self.claims = set()

    def record(self, run, day, url):
        if (run, day) in self.claims:
            return False
        self.claims.add((run, day))
        return True

    def release(self, run, day):
        self.claims.discard((run, day))


def test_material_announcements_are_listed_verbatim_at_the_top_of_the_digest():
    section = wd.pinned_section([NEWS, ROUTINE, STOCK])
    assert section.startswith("📌 持股公告（原文）")
    assert "3105 穩懋 12/07 15:09" in section and "8.46億元" in section
    assert "光寶科" not in section and "漲停" not in section          # only material company filings, never news
    assert wd.pinned_section([NEWS, ROUTINE]) is None


def test_a_material_filing_fires_one_targeted_analysis_and_never_twice(monkeypatch):
    fired = []

    async def fire(store, *, event_key, codes, reason, now=None):
        fired.append(codes)
        return {"state": "fired"}
    monkeypatch.setattr(wd.market_automation, "fire_analysis_event", fire)
    store = Store()
    assert asyncio.run(wd.fire_material_events(store, [STOCK, ROUTINE, NEWS])) == ["3105"]
    assert asyncio.run(wd.fire_material_events(store, [STOCK])) == []
    assert fired == [["3105"]]


def test_a_failed_fire_is_retried_on_the_next_pass(monkeypatch):
    results = iter([{"state": "error"}, {"state": "fired"}])

    async def fire(store, **kw):
        return next(results)
    monkeypatch.setattr(wd.market_automation, "fire_analysis_event", fire)
    store = Store()
    assert asyncio.run(wd.fire_material_events(store, [STOCK])) == []
    assert asyncio.run(wd.fire_material_events(store, [STOCK])) == ["3105"]


def test_a_missing_evening_run_is_rerun_once_then_reported(monkeypatch):
    fired, sent = [], []

    async def fire(run, text):
        fired.append(text)
        return "url"
    monkeypatch.setattr(wd.market_automation, "fire_routine", fire)
    send = lambda kind, title, body: sent.append((kind, title)) or {"sent": True}
    store = Store()
    monday = lambda h, m=0: datetime(2026, 12, 7, h, m, tzinfo=TPE)
    assert asyncio.run(wd.taiwan_catch_up(store, monday(22, 0), last_write=None, send=send)) == "waiting"
    assert asyncio.run(wd.taiwan_catch_up(store, monday(22, 40), last_write=None, send=send)) == "fired"
    assert asyncio.run(wd.taiwan_catch_up(store, monday(23, 0), last_write=None, send=send)) == "waiting"
    assert asyncio.run(wd.taiwan_catch_up(store, monday(23, 50), last_write=None, send=send)) == "alerted"
    assert asyncio.run(wd.taiwan_catch_up(store, monday(23, 55), last_write=None, send=send)) == "done"
    assert len(fired) == 1 and fired[0].startswith("補跑") and sent == [("attention", "市場 AI 分析｜台股收盤後未完成")]


def test_a_finished_run_weekends_and_late_restarts_do_nothing(monkeypatch):
    async def fire(run, text):
        raise AssertionError("must not fire")
    monkeypatch.setattr(wd.market_automation, "fire_routine", fire)
    store, send = Store(), lambda *a: {"sent": True}
    wrote = datetime(2026, 12, 7, 21, 20, tzinfo=TPE)
    assert asyncio.run(wd.taiwan_catch_up(store, datetime(2026, 12, 7, 22, 40, tzinfo=TPE), last_write=wrote, send=send)) == "ok"
    assert asyncio.run(wd.taiwan_catch_up(store, datetime(2026, 12, 6, 22, 40, tzinfo=TPE), last_write=None, send=send)) == "no-session"
    # after a pod restart past midnight the evening still belongs to Monday
    assert asyncio.run(wd.taiwan_catch_up(store, datetime(2026, 12, 8, 1, 0, tzinfo=TPE), last_write=wrote, send=send)) == "ok"


def test_the_taiwan_digest_and_the_mops_loop_use_these_guards():
    from pathlib import Path
    digest = Path("maya_sawa/services/news_digest.py").read_text(encoding="utf-8")
    loop = Path("maya_sawa/services/market_fundamentals.py").read_text(encoding="utf-8")
    assert "pinned_section(items" in digest and "watchlist_disclosures.run_pass(codes" in loop


RAW_SELF_REPORT = ("1.事實發生日:115/12/07\n(1)單月                     115年10月        114年10月      與去年同期增減%\n"
                   "                           ------------     ------------     ---------------\n"
                   " 營業收入(百萬元)              2,056             1,559               +31.88%\n"
                   " 稅前淨利(百萬元)                986               202              +388.12%\n"
                   " 歸屬母公司業主淨利(百萬元)      846               203              +316.75%\n"
                   " 每股盈餘(元)                   2.00              0.48              +316.67%\n (2)最近一季")


def test_self_reported_figures_are_pulled_out_of_the_boilerplate():
    assert wd.key_figures(RAW_SELF_REPORT) == "115年10月 營收 2,056 百萬（+31.88%）、淨利 846 百萬（+316.75%）、EPS 2.00（+316.67%）"
    assert wd.key_figures("1.事實發生日:115/12/07 2.董事會決議") is None
    item = {**STOCK, "raw": RAW_SELF_REPORT}
    assert "EPS 2.00（+316.67%）" in wd.pinned_section([item])

"""2026-12-10: the rolling US watch list (docs/US_WATCH.md).

Owner: "美股要自動抓強勢，累積出一個滾動式的追蹤清單，或是財報附近的自動進入追蹤清單，有狀況就馬上 telegram".
Broadcom (AVGO) reported on 12/9 after the close and rallied on 12/10 while nothing on the site followed it.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from maya_sawa.services import us_watch as uw

NY = ZoneInfo("America/New_York")
THU = datetime(2026, 12, 10, 10, 30, tzinfo=NY)


def mover(symbol, pct, cap=50e9, name=None):
    return {"symbol": symbol, "name": name or symbol, "pct": pct, "price": 100.0, "marketCap": cap}


def report(symbol, day, cap=100e9, timing="amc", name=None):
    return {"symbol": symbol, "name": name or symbol, "date": day, "timing": timing, "marketCap": cap}


def symbols(rows):
    return sorted(row["symbol"] for row in rows)


# ---- parsers ----

def test_yahoo_screener_rows_are_parsed():
    payload = {"finance": {"result": [{"quotes": [
        {"symbol": "AVGO", "shortName": "Broadcom Inc.", "regularMarketChangePercent": 6.46, "regularMarketPrice": 336.81,
         "marketCap": 1.58e12},
        {"symbol": "XYZ", "regularMarketChangePercent": None},
    ]}]}}
    assert uw.parse_screener(payload) == [
        {"symbol": "AVGO", "name": "Broadcom Inc.", "pct": 6.46, "price": 336.81, "marketCap": 1.58e12}]


def test_broken_screener_payload_is_empty_not_an_error():
    assert uw.parse_screener({}) == [] and uw.parse_screener({"finance": {"result": None}}) == []


def test_nasdaq_earnings_calendar_rows_are_parsed():
    payload = {"data": {"rows": [
        {"symbol": "AVGO", "name": "Broadcom Inc.", "marketCap": "$1,489,231,000,000", "time": "time-after-hours"},
        {"symbol": "ORCL", "name": "Oracle", "marketCap": "$600,000,000,000", "time": "time-pre-market"},
        {"symbol": "TINY", "name": "Tiny", "marketCap": "N/A", "time": "time-not-supplied"},
    ]}}
    rows = uw.parse_earnings_calendar(payload, "2026-12-09")
    assert rows[0] == {"symbol": "AVGO", "name": "Broadcom Inc.", "date": "2026-12-09", "timing": "amc", "marketCap": 1.489231e12}
    assert rows[1]["timing"] == "bmo" and rows[2]["marketCap"] is None and rows[2]["timing"] == ""


def test_empty_calendar_day_is_empty():
    assert uw.parse_earnings_calendar({"data": {"rows": None}}, "2026-12-12") == []


# ---- the list ----

def test_a_large_cap_up_5_percent_enters_and_is_announced():
    rows, entered = uw.update([], [mover("AVGO", 6.5, 1.5e12, "Broadcom")], [], THU)
    assert "AVGO" in symbols(rows) and [row["symbol"] for row in entered] == ["AVGO"]
    row = next(r for r in rows if r["symbol"] == "AVGO")
    assert row["reasons"][-1]["kind"] == "strong" and "+6.5%" in row["reasons"][-1]["detail"]


def test_small_caps_and_small_moves_stay_out():
    rows, entered = uw.update([], [mover("TINY", 30, 1e9), mover("MSFT", 2.0, 3e12)], [], THU)
    assert entered == [] and "TINY" not in symbols(rows) and "MSFT" not in symbols(rows)


def test_a_large_cap_reporting_within_two_days_enters_before_the_report():
    rows, entered = uw.update([], [], [report("ORCL", "2026-12-12", 6e11, "amc", "Oracle")], THU)
    row = next(r for r in rows if r["symbol"] == "ORCL")
    assert [r["symbol"] for r in entered] == ["ORCL"]
    assert row["earningsDate"] == "2026-12-12" and row["earningsTiming"] == "amc"
    assert "12/12" in row["reasons"][-1]["detail"] and "盤後" in row["reasons"][-1]["detail"]


def test_last_nights_report_still_enters_the_next_morning():
    rows, entered = uw.update([], [], [report("AVGO", "2026-12-09", 1.5e12)], THU)
    assert [r["symbol"] for r in entered] == ["AVGO"]


def test_reports_too_far_ahead_or_too_small_stay_out():
    rows, entered = uw.update([], [], [report("FAR", "2026-12-20"), report("SMALL", "2026-12-11", 5e9)], THU)
    assert entered == [] and "FAR" not in symbols(rows) and "SMALL" not in symbols(rows)


def test_a_stock_already_on_the_list_is_not_announced_again_but_its_reason_is_kept():
    rows, _ = uw.update([], [mover("NVDA", 5.5)], [], THU)
    rows, entered = uw.update(rows, [mover("NVDA", 7.0)], [], THU + timedelta(days=1))
    assert entered == []
    nvda = next(r for r in rows if r["symbol"] == "NVDA")
    assert len(nvda["reasons"]) == 2 and nvda["lastSeenAt"] == (THU + timedelta(days=1)).isoformat()


def test_the_same_reason_on_the_same_day_is_recorded_once():
    rows, _ = uw.update([], [mover("NVDA", 5.5)], [], THU)
    rows, _ = uw.update(rows, [mover("NVDA", 6.0)], [], THU + timedelta(minutes=15))
    assert len(next(r for r in rows if r["symbol"] == "NVDA")["reasons"]) == 1


def test_a_strong_stock_leaves_after_ten_quiet_days():
    rows, _ = uw.update([], [mover("NVDA", 5.5)], [], THU)
    rows, _ = uw.update(rows, [], [], THU + timedelta(days=uw.TTL_DAYS - 1))
    assert "NVDA" in symbols(rows)
    rows, _ = uw.update(rows, [], [], THU + timedelta(days=uw.TTL_DAYS + 1))
    assert "NVDA" not in symbols(rows)


def test_an_earnings_entry_stays_until_days_after_the_report():
    rows, _ = uw.update([], [], [report("ORCL", "2026-12-12")], THU)
    later = datetime(2026, 12, 12, 10, tzinfo=NY) + timedelta(days=uw.EARNINGS_KEEP_DAYS - 1)
    rows, _ = uw.update(rows, [], [], later)  # past the plain TTL from entry? no, but within the post-report window
    assert "ORCL" in symbols(rows)
    rows, _ = uw.update(rows, [], [], datetime(2026, 12, 12, 10, tzinfo=NY) + timedelta(days=uw.TTL_DAYS + uw.EARNINGS_KEEP_DAYS))
    assert "ORCL" not in symbols(rows)


def test_avgo_is_always_followed_and_never_expires():
    rows, entered = uw.update([], [], [], THU)
    assert "AVGO" in symbols(rows) and entered == []  # pinned, not announced as a discovery
    rows, _ = uw.update(rows, [], [], THU + timedelta(days=90))
    assert "AVGO" in symbols(rows)


def test_the_list_keeps_the_most_recently_strong_when_full():
    rows = []
    for index in range(uw.MAX_ROWS + 5):
        rows, _ = uw.update(rows, [mover(f"S{index:02d}", 6)], [], THU + timedelta(minutes=index))
    assert len(rows) == uw.MAX_ROWS
    assert "S00" not in symbols(rows) and f"S{uw.MAX_ROWS + 4:02d}" in symbols(rows) and "AVGO" in symbols(rows)


def test_analyst_nomination_enters_with_its_reason():
    rows, entered = uw.nominate([], "pltr", "Palantir", "財報後連三日強勢，AI 軟體需求印證", THU)
    assert [r["symbol"] for r in entered] == ["PLTR"]
    assert next(r for r in rows if r["symbol"] == "PLTR")["reasons"][-1]["kind"] == "analyst"


def test_entry_message_names_the_reason():
    rows, entered = uw.update([], [], [report("ORCL", "2026-12-12", 6e11, "amc", "Oracle")], THU)
    title, body = uw.entry_message(entered[0])
    assert "ORCL Oracle" in title and "財報" in body and "12/12" in body


def test_alert_items_carry_the_reason_for_intraday_messages():
    rows, _ = uw.update([], [], [report("AVGO", "2026-12-09", 1.5e12, "amc", "Broadcom")], THU)
    item = next(i for i in uw.alert_items(rows) if i["code"] == "AVGO")
    assert item["market"] == "US" and "財報" in item["context"]


def test_calendar_days_cover_last_night_to_two_days_ahead():
    assert uw.calendar_days(THU.date()) == ["2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12"]


def test_the_list_round_trips_through_the_database():
    from sqlalchemy import create_engine
    from maya_sawa.databases.us_watch_db import UsWatchDatabase
    db = UsWatchDatabase(create_engine("sqlite://"))
    rows, _ = uw.update([], [mover("NVDA", 5.5, name="NVIDIA")], [report("AVGO", "2026-12-09", 1.5e12, "amc", "Broadcom")], THU)
    db.save(rows)
    assert db.load() == rows


def test_monitor_announces_new_entries_once_and_keeps_the_calendar_for_the_day():
    from sqlalchemy import create_engine
    from maya_sawa.databases.us_watch_db import UsWatchDatabase
    sent, calendar_calls = [], []

    def earnings(client, today):
        calendar_calls.append(today)
        return [report("ORCL", "2026-12-11", 6e11, "amc", "Oracle")]

    from sqlalchemy.pool import StaticPool
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})  # refresh runs in a thread
    monitor = uw.UsWatchMonitor(db=UsWatchDatabase(engine), send=lambda *a: sent.append(a),
                                movers=lambda client: [mover("NVDA", 5.5, name="NVIDIA")], earnings=earnings)
    import asyncio
    asyncio.run(monitor.refresh(THU))
    asyncio.run(monitor.refresh(THU + timedelta(minutes=5)))   # too soon: not screened again
    asyncio.run(monitor.refresh(THU + timedelta(minutes=20)))  # screened again, nothing new
    assert sorted(a[1].split("：")[1].split()[0] for a in sent) == ["NVDA", "ORCL"]
    assert all(a[0] == "move_quiet" for a in sent) and calendar_calls == [THU.date()]
    items = asyncio.run(monitor.items())
    assert {i["code"] for i in items} == {"AVGO", "NVDA", "ORCL"}


def test_screening_runs_from_premarket_to_after_hours_on_weekdays():
    assert uw.in_screen_hours(datetime(2026, 12, 10, 4, 0, tzinfo=NY))
    assert uw.in_screen_hours(datetime(2026, 12, 10, 19, 59, tzinfo=NY))
    assert not uw.in_screen_hours(datetime(2026, 12, 10, 20, 0, tzinfo=NY))
    assert not uw.in_screen_hours(datetime(2026, 12, 12, 10, 0, tzinfo=NY))

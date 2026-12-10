"""2026-11-16: intraday move alerts to Telegram (docs/INTRADAY_ALERTS.md).

Fires on a ±5% move against the prior close, and on a 5-point pullback from the day's high (+10% -> +5% counts) or a
5-point bounce from the day's low. Both directions are reported; each situation is reported once.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from maya_sawa.services import intraday_alerts as ia
import pytest


@pytest.fixture(autouse=True)
def _no_real_redis(monkeypatch):
    """Monitors built without a state_store would try the real Redis; these tests never want that."""
    monkeypatch.setattr(ia.RedisStateStore, "get", lambda self, key: None)
    monkeypatch.setattr(ia.RedisStateStore, "set", lambda self, key, value, ttl_seconds: None)

TZ = ZoneInfo("Asia/Taipei")
MON_10AM = datetime(2026, 11, 16, 10, 0, tzinfo=TZ)


def q(pct, symbol="2330", name="台積電", close=1000.0):
    return {"symbol": symbol, "name": name, "productType": "stock", "close": close, "changePercent": pct}


def run(pcts, symbol="2330", state=None, *, minutes=0):
    """Feed a path of change-percents; return (all alert texts, final state)."""
    state, out = state or {}, []
    for index, pct in enumerate(pcts):
        state, alerts = ia.evaluate(state, q(pct, symbol), MON_10AM + timedelta(minutes=index * minutes))
        out += alerts
    return out, state


def kinds(alerts):
    return [a["kind"] for a in alerts]


def test_quiet_moves_do_not_alert():
    assert run([0.5, -1.2, 2.9, 1.0, -1.5, -2.0, 2.5])[0] == []


def test_a_rise_past_5_percent_alerts_once():
    alerts, _ = run([3, 5.2, 5.6, 6.1])
    assert kinds(alerts) == ["rise"] and alerts[0]["direction"] == "up"


def test_a_fall_past_5_percent_alerts_once():
    alerts, _ = run([-2, -5.1, -5.5])
    assert kinds(alerts) == ["fall"] and alerts[0]["direction"] == "down"


def test_further_rises_require_three_points_even_when_they_happen_immediately():
    alerts, _ = run([5.2, 7.1, 8.19, 8.2, 9.6])
    assert kinds(alerts) == ["rise", "rise"]
    assert [a["pct"] for a in alerts] == [5.2, 8.2]


def test_falling_five_points_from_a_ten_percent_high_alerts():
    # +10% at the high, back to +5% = a 5-point pullback, even though the stock is still up 5% on the day
    alerts, _ = run([6, 8, 10, 9, 7, 5.0])
    pullback = [a for a in alerts if a["kind"] == "pullback"]
    assert len(pullback) == 1 and pullback[0]["high"] == 10 and pullback[0]["pct"] == 5.0


def test_pullback_is_reported_once_then_needs_another_five_points():
    alerts, _ = run([10, 5, 4.5, 4, 0.0, -0.2], minutes=10)
    assert [a["kind"] for a in alerts if a["kind"] == "pullback"] == ["pullback", "pullback"]


def test_a_new_high_re_arms_the_pullback_but_it_must_move_three_points_further():
    alerts, _ = run([10, 5, 9.9, 9.95, 4.9, 9.4, 2.0])
    assert [a["pct"] for a in alerts if a["kind"] == "pullback"] == [5.0, 2.0]


def test_7765_early_rise_and_bounce_share_one_alert():
    alerts, state = run([1.4, 5.5, 7.5, 7.5], symbol="7765", minutes=2)
    assert kinds(alerts) == ["rise"]
    assert ia.evaluate(state, q(7.5, "7765"), MON_10AM + timedelta(minutes=31))[1] == []


def test_first_opposite_direction_and_fresh_amplitude_still_alert():
    alerts, _ = run([5.5, 7.5, 2.4, 8.5], symbol="7765")
    assert kinds(alerts) == ["rise", "pullback", "rise"]
    assert alerts[-1]["pct"] == 8.5


def test_four_percent_bounce_and_five_percent_rise_do_not_announce_same_move_twice():
    alerts, _ = run([-1, 4, 5, 6.99, 7], symbol="7765", minutes=45)
    assert [(a["kind"], a["pct"]) for a in alerts] == [("bounce", 4), ("rise", 7)]


def test_further_falls_require_three_more_points_below_last_alert():
    alerts, _ = run([-5.4, -7.99, -8.4, -9.9])
    assert [(a["kind"], a["pct"]) for a in alerts] == [("fall", -5.4), ("fall", -8.4)]


def test_bouncing_five_points_from_a_ten_percent_low_alerts():
    alerts, _ = run([-6, -8, -10, -7, -5.0])
    assert [a["kind"] for a in alerts if a["kind"] == "bounce"] == ["bounce"]


def test_small_swings_inside_a_quiet_day_do_not_trigger_pullback():
    assert [a for a in run([1, 2, 3, 4, 4.9, 0.0])[0] if a["kind"] == "pullback"] == []


def test_each_stock_and_each_day_has_its_own_state():
    _, state = run([5.5], symbol="2330")
    alerts, _ = run([5.5], symbol="2454", state=state)
    assert kinds(alerts) == ["rise"]
    tomorrow = datetime(2026, 11, 17, 10, 0, tzinfo=TZ)
    state, alerts = ia.evaluate(state, q(5.5), tomorrow)
    assert kinds(alerts) == ["rise"]


def test_only_trading_hours_of_stocks_count():
    saturday = datetime(2026, 11, 14, 10, 0, tzinfo=TZ)
    before_open = datetime(2026, 11, 16, 8, 30, tzinfo=TZ)
    after_close = datetime(2026, 11, 16, 14, 30, tzinfo=TZ)
    assert not any(ia.in_trading_hours(t) for t in (saturday, before_open, after_close))
    assert ia.in_trading_hours(MON_10AM) and ia.in_trading_hours(datetime(2026, 11, 16, 13, 30, tzinfo=TZ))


def test_futures_and_rows_without_a_price_are_ignored():
    state, alerts = ia.evaluate({}, {**q(9.0), "productType": "futures"}, MON_10AM)
    assert alerts == []
    state, alerts = ia.evaluate({}, {**q(9.0), "close": 0}, MON_10AM)
    assert alerts == []


def test_a_stale_snapshot_from_an_earlier_day_is_ignored():
    # a weekday market holiday: Shioaji still returns yesterday's snapshot
    stale = {**q(8.0), "timestamp": "2026-11-13T13:30:00+08:00"}
    assert ia.evaluate({}, stale, MON_10AM)[1] == []
    fresh = {**q(8.0), "timestamp": "2026-11-16T09:58:00+08:00"}
    assert [a["kind"] for a in ia.evaluate({}, fresh, MON_10AM)[1]] == ["rise"]


def test_message_names_the_stock_and_the_numbers():
    alerts, _ = run([10, 5.0])
    pull = next(a for a in alerts if a["kind"] == "pullback")
    assert "2330 台積電" in pull["title"] and "回落" in pull["title"]
    assert "+10.0%" in pull["body"] and "+5.0%" in pull["body"]
    rise = run([5.3])[0][0]
    assert "上漲" in rise["title"] and "+5.3%" in rise["body"]
    fall = run([-5.3])[0][0]
    assert "下跌" in fall["title"] and "-5.3%" in fall["body"]


def test_rises_are_updates_and_drops_need_attention():
    assert run([5.3])[0][0]["telegram"] == "update"
    assert run([-5.3])[0][0]["telegram"] == "attention"
    assert next(a for a in run([10, 5])[0] if a["kind"] == "pullback")["telegram"] == "attention"


def test_notify_sends_every_alert_and_survives_a_failing_send(monkeypatch):
    sent = []

    def fake_send(kind, title, body=""):
        sent.append((kind, title))
        if len(sent) == 1:
            raise RuntimeError("telegram down")
        return {"sent": True}

    monkeypatch.setattr(ia.telegram_notify, "send", fake_send)
    alerts, _ = run([10, 5.0])
    ia.notify(alerts)
    assert len(sent) == len(alerts) >= 2


# ---- scope: current holdings + everything held or traded since Monday of this week (2026-11-16) ----
import json
from datetime import timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from maya_sawa.databases import market_dashboard_db as mdb


def test_the_week_starts_on_monday_taipei_midnight():
    assert ia.week_start(datetime(2026, 11, 18, 10, 0, tzinfo=TZ)) == datetime(2026, 11, 16, 0, 0, tzinfo=TZ)
    assert ia.week_start(datetime(2026, 11, 16, 9, 5, tzinfo=TZ)) == datetime(2026, 11, 16, 0, 0, tzinfo=TZ)
    assert ia.week_start(datetime(2026, 11, 22, 23, 0, tzinfo=TZ)) == datetime(2026, 11, 16, 0, 0, tzinfo=TZ)


def test_symbols_held_in_any_snapshot_this_week_are_in_scope():
    engine = create_engine("sqlite://")
    mdb.MarketDashboardSnapshot.metadata.create_all(engine, tables=[mdb.MarketDashboardSnapshot.__table__])
    db = mdb.MarketDashboardDatabase.__new__(mdb.MarketDashboardDatabase)
    db.engine, db.sessions = engine, sessionmaker(bind=engine)

    ids = iter(range(1, 99))  # SQLite does not autoincrement BigInteger

    def snap(at, items):
        with db.sessions.begin() as s:
            s.add(mdb.MarketDashboardSnapshot(id=next(ids), source="shioaji", snapshot_at=at, created_at=at,
                                              positions=json.dumps([{"code": c, "name": c, "productType": t} for c, t in items])))

    snap(datetime(2026, 11, 13, 12, 0, tzinfo=timezone.utc), [("1101", "stock")])                   # last week: out
    snap(datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc), [("2330", "stock"), ("TXF", "futures")])  # sold since
    snap(datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc), [("2454", "stock")])
    got = db.traded_since(datetime(2026, 11, 16, 0, 0, tzinfo=TZ))
    assert sorted((i["code"], i["productType"]) for i in got) == [("2330", "stock"), ("2454", "stock"), ("TXF", "futures")]
    assert db.traded_since(datetime(2026, 12, 1, tzinfo=TZ)) == []


def test_japanese_and_other_foreign_stocks_never_go_to_the_taiwan_quote_feed():
    # 6834 is a Japanese stock held through IBKR; Shioaji would look up Taiwan's 6834 and alert on the wrong company
    from maya_sawa.services.shioaji_market import ShioajiMarketService
    items = [{"code": "6834", "productType": "stock", "market": "JP"}, {"code": "2330", "productType": "stock", "market": "TW"},
             {"code": "0050", "productType": "stock"}, {"code": "AAPL", "productType": "stock", "market": "US"},
             {"code": "TXF", "productType": "futures", "market": "TW"}]
    assert [i["code"] for i in ShioajiMarketService._taiwan_only(items)] == ["2330", "0050", "TXF"]


# ---- 2026-11-16: Japanese stocks, multi-day streaks and next-day reversals ----
import asyncio

JST = ZoneInfo("Asia/Tokyo")
JP_MON_10AM = datetime(2026, 11, 16, 10, 0, tzinfo=JST)


def jq(pct, history=(), code="6834", name="精工電子", ts="2026-11-16T09:58:00+09:00"):
    return {"symbol": code, "name": name, "productType": "stock", "market": "JP", "close": 6500.0, "changePercent": pct,
            "timestamp": ts, "history": list(history)}


def test_japan_trades_9_to_1530_tokyo_time_and_taiwan_9_to_1330_taipei():
    assert ia.in_trading_hours(datetime(2026, 11, 16, 14, 0, tzinfo=JST), "JP")
    assert not ia.in_trading_hours(datetime(2026, 11, 16, 15, 31, tzinfo=JST), "JP")
    assert not ia.in_trading_hours(datetime(2026, 11, 16, 8, 59, tzinfo=JST), "JP")
    assert not ia.in_trading_hours(datetime(2026, 11, 14, 10, 0, tzinfo=JST), "JP")
    # 15:00 Tokyo = 14:00 Taipei: Japan still trading, Taiwan closed
    assert ia.in_trading_hours(datetime(2026, 11, 16, 15, 0, tzinfo=JST), "JP")
    assert not ia.in_trading_hours(datetime(2026, 11, 16, 15, 0, tzinfo=JST))
    assert ia.in_trading_hours(MON_10AM)


def test_a_japanese_stock_alerts_with_its_market_named():
    _, alerts = ia.evaluate({}, jq(5.6), JP_MON_10AM)
    assert [a["kind"] for a in alerts] == ["rise"]
    assert "6834 精工電子" in alerts[0]["title"] and "日股" in alerts[0]["title"]


def test_japanese_and_taiwanese_stocks_with_the_same_code_do_not_share_state():
    state, a1 = ia.evaluate({}, jq(5.6), JP_MON_10AM)
    state, a2 = ia.evaluate(state, {**q(5.6, symbol="6834"), "timestamp": "2026-11-16T10:00:00+08:00"}, MON_10AM)
    assert len(a1) == 1 and len(a2) == 1 and "日股" not in a2[0]["title"]


def test_japan_snapshot_date_is_checked_against_the_tokyo_date():
    _, alerts = ia.evaluate({}, jq(5.6, ts="2026-11-13T15:00:00+09:00"), JP_MON_10AM)
    assert alerts == []


def test_a_second_day_over_5_percent_in_a_row_is_called_out():
    _, alerts = ia.evaluate({}, q(5.4) | {"history": [1.0, 6.2]}, MON_10AM)
    assert len(alerts) == 1 and alerts[0]["streak"] == 2
    assert "連續 2 天" in alerts[0]["title"] and "漲超過 5%" in alerts[0]["title"] and alerts[0]["telegram"] == "attention"
    assert "+6.2%" in alerts[0]["body"] and "+5.4%" in alerts[0]["body"]


def test_longer_streaks_count_every_qualifying_day_and_stop_at_the_first_gap():
    _, alerts = ia.evaluate({}, q(-5.2) | {"history": [3.0, -5.5, -7.1, -6.0]}, MON_10AM)
    assert alerts[0]["streak"] == 4 and "連續 4 天" in alerts[0]["title"] and "跌超過 5%" in alerts[0]["title"]


def test_a_move_the_day_after_a_gap_is_not_a_streak():
    _, alerts = ia.evaluate({}, q(5.4) | {"history": [6.5, 2.0]}, MON_10AM)
    assert alerts[0].get("streak") is None and "連續" not in alerts[0]["title"]


def test_a_5_percent_move_against_yesterdays_5_percent_move_is_a_next_day_reversal():
    _, alerts = ia.evaluate({}, q(-5.3) | {"history": [0.4, 6.2]}, MON_10AM)
    assert alerts[0]["reversal"] is True and "隔日反向" in alerts[0]["title"] and alerts[0]["telegram"] == "attention"
    assert "+6.2%" in alerts[0]["body"] and "-5.3%" in alerts[0]["body"]
    _, up = ia.evaluate({}, q(5.3) | {"history": [-7.0]}, MON_10AM)
    assert up[0]["reversal"] is True


def test_a_small_yesterday_means_no_special_note_and_a_rise_stays_a_plain_update():
    _, alerts = ia.evaluate({}, q(5.4) | {"history": [4.9]}, MON_10AM)
    assert alerts[0].get("reversal") is None and alerts[0].get("streak") is None and alerts[0]["telegram"] == "update"
    _, none = ia.evaluate({}, q(5.4), MON_10AM)
    assert none[0]["telegram"] == "update"


def test_yahoo_daily_chart_gives_todays_move_and_the_completed_days_before():
    chart = {"chart": {"result": [{
        "meta": {"symbol": "6834.T", "shortName": "SEIKO ELECTRIC", "regularMarketPrice": 1155.0, "regularMarketTime": 1795051080,
                 "gmtoffset": 32400, "exchangeTimezoneName": "Asia/Tokyo"},
        "timestamp": [1794528000, 1794787200, 1794873600, 1794960000, 1795046400],  # 11/13, 11/16 .. 11/19 (JST 09:00)
        "indicators": {"quote": [{"close": [1000.0, 1050.0, 1102.5, 1100.0, 1155.0]}]}}]}}
    quote = ia.parse_yahoo_chart(chart, "6834", datetime(2026, 11, 19, 10, 0, tzinfo=JST).date())
    assert quote["market"] == "JP" and quote["symbol"] == "6834" and quote["close"] == 1155.0
    assert quote["changePercent"] == 5.0                    # 1155 vs yesterday's 1100
    assert quote["history"] == [5.0, 5.0, -0.23]            # completed days, oldest first; first candle has no prior close
    assert quote["timestamp"].startswith("2026-11-19")


def test_yahoo_chart_without_a_candle_for_today_is_a_holiday_or_not_open_yet():
    chart = {"chart": {"result": [{"meta": {"regularMarketPrice": 10}, "timestamp": [1794528000, 1794787200],
                                   "indicators": {"quote": [{"close": [10.0, 11.0]}]}}]}}
    assert ia.parse_yahoo_chart(chart, "6834", datetime(2026, 11, 19, tzinfo=JST).date()) is None
    assert ia.parse_yahoo_chart({"chart": {"result": None}}, "6834", datetime(2026, 11, 19, tzinfo=JST).date()) is None


def test_taiwan_daily_history_turns_official_closes_into_percent_moves():
    points = [{"date": "2026-11-12", "sources": {"twse:daily-price": {"close": 100.0, "change": 1.0}}},
              {"date": "2026-11-13", "sources": {"twse:daily-price": {"close": 106.0, "change": 6.0}}},
              {"date": "2026-11-16", "sources": {"twse:daily-price": {"close": 112.0, "change": 6.0}}}]  # today: excluded
    assert ia.pcts_from_points(points, "2026-11-16") == [1.01, 6.0]


def test_monitor_alerts_japanese_stocks_through_the_fetcher_and_attaches_a_streak(monkeypatch):
    sent = []
    monkeypatch.setattr(ia.telegram_notify, "send", lambda kind, title, body="": sent.append((kind, title)) or {"sent": True})
    monitor = ia.IntradayAlertMonitor(fetch_japan=lambda items, today: [jq(5.6, history=[6.0])])
    alerts = asyncio.run(monitor.check_japan([{"code": "6834", "name": "精工電子", "productType": "stock", "market": "JP"}], JP_MON_10AM))
    assert len(alerts) == 1 and alerts[0]["streak"] == 2 and sent and sent[0][0] == "attention"
    # throttled: asking again right away does not hit Yahoo again
    monitor2 = ia.IntradayAlertMonitor(fetch_japan=lambda items, today: (_ for _ in ()).throw(AssertionError("fetched twice")))
    monitor2._last_japan = JP_MON_10AM
    assert asyncio.run(monitor2.check_japan([{"code": "6834", "productType": "stock", "market": "JP"}], JP_MON_10AM)) == []


def test_monitor_outside_japan_hours_does_not_call_yahoo():
    monitor = ia.IntradayAlertMonitor(fetch_japan=lambda items, today: (_ for _ in ()).throw(AssertionError("fetched")))
    night = datetime(2026, 11, 16, 20, 0, tzinfo=JST)
    assert asyncio.run(monitor.check_japan([{"code": "6834", "productType": "stock", "market": "JP"}], night)) == []


def test_monitor_gives_taiwan_quotes_their_daily_history(monkeypatch):
    monkeypatch.setattr(ia.telegram_notify, "send", lambda *a, **k: {"sent": True})
    monitor = ia.IntradayAlertMonitor(history_taiwan=lambda code, today: [6.0])
    alerts = asyncio.run(monitor.check([q(5.5)], MON_10AM))
    assert alerts and alerts[0]["streak"] == 2


# 2026-11-30: Taiwan and SOX moving together on volume is sent to Telegram once, after the close.
def test_synchronised_move_is_sent_once_after_the_taiwan_close(monkeypatch):
    sent = []
    monkeypatch.setattr(ia.telegram_notify, "send", lambda kind, title, body="": sent.append((kind, title, body)) or {"sent": True})
    item = {"id": "resonance", "level": "warn", "dir": "up", "zh": "台股與費半同步帶量上揚：加權指數 +1.30%", "en": "up together"}
    calls = []
    monitor = ia.IntradayAlertMonitor(status=lambda now: calls.append(now) or {"asOf": "2026-11-30", "final": True, "items": [item]})
    before_close = datetime(2026, 11, 30, 13, 0, tzinfo=ia.TAIPEI)
    after_close = datetime(2026, 11, 30, 14, 0, tzinfo=ia.TAIPEI)
    assert asyncio.run(monitor.check_resonance(before_close)) == [] and not calls
    assert len(asyncio.run(monitor.check_resonance(after_close))) == 1
    assert sent[0][0] == "attention" and "同步帶量上揚" in sent[0][1]
    assert asyncio.run(monitor.check_resonance(after_close)) == [] and len(sent) == 1       # once a day
    assert asyncio.run(monitor.check_resonance(datetime(2026, 11, 28, 14, 0, tzinfo=ia.TAIPEI))) == []   # Saturday


def test_no_message_without_the_item_and_a_not_final_status_is_asked_again(monkeypatch):
    monkeypatch.setattr(ia.telegram_notify, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    answers = iter([{"asOf": "2026-11-30", "final": False, "items": []}, {"asOf": "2026-11-30", "final": True, "items": []}])
    monitor = ia.IntradayAlertMonitor(status=lambda now: next(answers))
    after_close = datetime(2026, 11, 30, 14, 0, tzinfo=ia.TAIPEI)
    assert asyncio.run(monitor.check_resonance(after_close)) == []
    assert asyncio.run(monitor.check_resonance(after_close)) == []
    assert asyncio.run(monitor.check_resonance(after_close)) == []   # third call: the day is settled, status is not asked again


def test_strategy_reading_is_sent_every_trading_day_after_the_close_as_lines(monkeypatch):
    sent = []
    monkeypatch.setattr(ia.telegram_notify, "send", lambda kind, title, body="": sent.append((kind, title, body)) or {"sent": True})
    item = {"id": "strategy", "level": "info", "zh": "動能策略｜續抱觀察；收 40,000；月線 39,000", "en": "x"}
    monitor = ia.IntradayAlertMonitor(status=lambda now: {"asOf": now.date().isoformat(), "final": True, "items": [item]})
    day1 = datetime(2026, 11, 30, 14, 0, tzinfo=ia.TAIPEI)
    assert len(asyncio.run(monitor.check_strategy(day1))) == 1
    assert asyncio.run(monitor.check_strategy(day1)) == []
    assert len(asyncio.run(monitor.check_strategy(datetime(2026, 12, 1, 14, 0, tzinfo=ia.TAIPEI)))) == 1
    assert sent[0][1] == "動能策略｜續抱觀察" and "\n月線 39,000" in sent[0][2]


# 2026-12-04: a deploy restarted the pod after the close and the momentum message went out a second time.
def test_after_close_message_is_not_repeated_by_a_restarted_pod(monkeypatch):
    sent = []
    monkeypatch.setattr(ia.telegram_notify, "send", lambda kind, title, body="": sent.append(title) or {"sent": True})
    item = {"id": "strategy", "zh": "動能策略｜確認 1/4 項：續抱觀察；收 40,963"}
    status = lambda now: {"asOf": "2026-12-04", "final": True, "items": [item]}

    class Store:
        claims = set()
        sessions = object()
        def record(self, run, day, url):
            if (run, day) in self.claims:
                return False
            self.claims.add((run, day))
            return True
        def release(self, run, day):
            self.claims.discard((run, day))

    store = Store()
    after_close = datetime(2026, 12, 4, 22, 7, tzinfo=ia.TAIPEI)
    first = ia.IntradayAlertMonitor(status=status, store=store)
    restarted = ia.IntradayAlertMonitor(status=status, store=store)
    assert len(asyncio.run(first.check_strategy(after_close))) == 1
    assert asyncio.run(restarted.check_strategy(after_close.replace(minute=18))) == []
    assert len(sent) == 1


# ---- 2026-12-10: US stocks on the rolling US watch list (docs/US_WATCH.md) ----
from datetime import date

NY = ZoneInfo("America/New_York")
US_THU_1030 = datetime(2026, 12, 10, 10, 30, tzinfo=NY)


def uq(pct, code="AVGO", name="Broadcom", ts="2026-12-10T10:29:00-05:00", **extra):
    return {"symbol": code, "name": name, "productType": "stock", "market": "US", "close": 336.81, "changePercent": pct,
            "timestamp": ts, "history": [], **extra}


def test_us_trades_930_to_1600_new_york_time():
    assert ia.in_trading_hours(US_THU_1030, "US")
    assert ia.in_trading_hours(datetime(2026, 12, 10, 9, 30, tzinfo=NY), "US")
    assert not ia.in_trading_hours(datetime(2026, 12, 10, 9, 29, tzinfo=NY), "US")
    assert not ia.in_trading_hours(datetime(2026, 12, 10, 16, 1, tzinfo=NY), "US")
    assert not ia.in_trading_hours(datetime(2026, 12, 12, 11, 0, tzinfo=NY), "US")


def test_a_us_stock_alerts_with_its_market_named_and_why_it_is_followed():
    _, alerts = ia.evaluate({}, uq(6.5, context="追蹤原因：財報 12/9 盤後"), US_THU_1030)
    assert [a["kind"] for a in alerts] == ["rise"]
    assert "AVGO Broadcom" in alerts[0]["title"] and "美股" in alerts[0]["title"]
    assert "追蹤原因：財報 12/9 盤後" in alerts[0]["body"]


def test_us_snapshot_date_is_checked_against_the_new_york_date():
    # 21:00 Taipei on Thursday is still Thursday morning in New York
    _, alerts = ia.evaluate({}, uq(6.5), datetime(2026, 12, 10, 23, 30, tzinfo=TZ))
    assert len(alerts) == 1
    _, stale = ia.evaluate({}, uq(6.5, ts="2026-12-09T15:59:00-05:00"), US_THU_1030)
    assert stale == []


def test_yahoo_daily_bars_of_a_us_stock_are_dated_in_new_york():
    # 09:30 New York on 12/10 is 22:30 Taipei and 23:30 Tokyo: still 12/10, but 12/11 in no timezone a reader would use
    stamps = [int(datetime(2026, 12, d, 9, 30, tzinfo=NY).timestamp()) for d in (8, 9, 10)]
    chart = {"chart": {"result": [{"meta": {"regularMarketPrice": 336.81, "shortName": "Broadcom Inc."}, "timestamp": stamps,
                                   "indicators": {"quote": [{"close": [310.0, 316.37, 330.0], "volume": [1, 2, 3]}]}}]}}
    quote = ia.parse_yahoo_chart(chart, "AVGO", date(2026, 12, 10), market="US")
    assert quote["market"] == "US" and quote["changePercent"] == round((336.81 / 316.37 - 1) * 100, 2)
    assert quote["history"] == [2.05]


def test_us_quotes_are_polled_at_most_every_two_minutes_and_only_in_session():
    calls = []

    def fetch(items, today):
        calls.append(today)
        return [uq(1.0)]

    monitor = ia.IntradayAlertMonitor(fetch_us=fetch, store=None)
    items = [{"code": "AVGO", "name": "Broadcom", "market": "US"}]
    asyncio.run(monitor.check_us(items, US_THU_1030))
    asyncio.run(monitor.check_us(items, US_THU_1030 + timedelta(seconds=60)))
    asyncio.run(monitor.check_us(items, datetime(2026, 12, 10, 17, 0, tzinfo=NY)))
    assert calls == [date(2026, 12, 10)]


# 2026-12-11: a redeploy (new pod, empty memory) re-sent SKYD at +6.8% a minute after +7.3% had already gone out.
# The "last alerted at" levels now survive a restart, so the 3-point step still applies afterwards.
class FakeStateStore:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ttl_seconds):
        self.data[key] = value


def _us_monitor(store, quotes):
    return ia.IntradayAlertMonitor(fetch_us=lambda items, today: quotes, store=None, state_store=store)


def test_a_restart_does_not_repeat_a_level_that_was_already_sent(monkeypatch):
    sent = []
    monkeypatch.setattr(ia.telegram_notify, "send", lambda kind, title, body="": sent.append(title) or {"sent": True})
    store = FakeStateStore()
    items = [{"code": "SKYD", "name": "Skydance", "market": "US"}]
    first = _us_monitor(store, [uq(7.3, code="SKYD", name="Skydance")])
    assert len(asyncio.run(first.check_us(items, US_THU_1030))) == 1
    restarted = _us_monitor(store, [uq(6.8, code="SKYD", name="Skydance")])   # new process, empty memory
    assert asyncio.run(restarted.check_us(items, US_THU_1030 + timedelta(minutes=47))) == []
    assert len(sent) == 1


def test_after_a_restart_the_next_alert_still_needs_three_more_points(monkeypatch):
    monkeypatch.setattr(ia.telegram_notify, "send", lambda *a, **k: {"sent": True})
    store = FakeStateStore()
    items = [{"code": "SKYD", "name": "Skydance", "market": "US"}]
    asyncio.run(_us_monitor(store, [uq(7.3, code="SKYD")]).check_us(items, US_THU_1030))
    again = _us_monitor(store, [uq(9.9, code="SKYD")])
    assert asyncio.run(again.check_us(items, US_THU_1030 + timedelta(minutes=10))) == []
    third = _us_monitor(store, [uq(10.4, code="SKYD")])
    assert len(asyncio.run(third.check_us(items, US_THU_1030 + timedelta(minutes=20)))) == 1


def test_saved_state_is_for_one_symbol_on_one_day(monkeypatch):
    monkeypatch.setattr(ia.telegram_notify, "send", lambda *a, **k: {"sent": True})
    store = FakeStateStore()
    items = [{"code": "SKYD", "name": "Skydance", "market": "US"}]
    asyncio.run(_us_monitor(store, [uq(7.3, code="SKYD")]).check_us(items, US_THU_1030))
    other = _us_monitor(store, [uq(6.8, code="CIEN", name="Ciena")])   # a different stock is not silenced
    assert len(asyncio.run(other.check_us(items, US_THU_1030 + timedelta(minutes=5)))) == 1
    next_day = datetime(2026, 12, 11, 10, 30, tzinfo=NY)
    tomorrow = _us_monitor(store, [uq(6.8, code="SKYD", ts="2026-12-11T10:29:00-05:00")])
    assert len(asyncio.run(tomorrow.check_us(items, next_day))) == 1


def test_a_broken_state_store_never_blocks_alerts(monkeypatch):
    monkeypatch.setattr(ia.telegram_notify, "send", lambda *a, **k: {"sent": True})

    class Broken:
        def get(self, key): raise RuntimeError("redis down")
        def set(self, key, value, ttl_seconds): raise RuntimeError("redis down")

    items = [{"code": "SKYD", "name": "Skydance", "market": "US"}]
    assert len(asyncio.run(_us_monitor(Broken(), [uq(7.3, code="SKYD")]).check_us(items, US_THU_1030))) == 1

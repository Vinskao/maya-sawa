from datetime import date, timedelta

from maya_sawa.services import trend_turn as tt


def _days(n, start=date(2025, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _series(values):
    return dict(zip(_days(len(values)), values))


def _sig(result, key):
    return next(s for s in result["signals"] if s["key"] == key)


def test_bear_market_below_every_average_with_selling_and_shorts():
    closes = [30000 - i * 20 for i in range(260)]               # falling for a year
    turnover = [5000] * 257 + [5200, 5100, 4000]                # last day up? no: falling, rebound on thin volume below
    closes[-1] = closes[-2] + 50                                # a small rebound today
    taiex, volume = _series(closes), _series(turnover)
    margin = _series([3000 - i for i in range(254)] + [2750, 2752, 2755, 2758, 2760, 2765])
    cash = [{"date": d, "foreign": -2e10} for d in _days(5)]
    futures = [{"date": d, "oi": -30000 - i * 100} for i, d in enumerate(_days(8))]
    r = tt.evaluate(taiex, volume, margin, cash, futures)
    assert _sig(r, "annual")["side"] == "bear"
    assert _sig(r, "averages")["side"] == "bear"
    assert _sig(r, "volume")["side"] == "bear"                  # up day on below-average volume
    assert _sig(r, "foreignCash")["side"] == "bear"
    assert _sig(r, "foreignFutures")["side"] == "bear"
    assert _sig(r, "margin")["side"] == "bear"                  # margin rising while the index fell
    assert r["state"] == "bear" and r["counts"]["bear"] == 6
    assert r["levels"]["averages"]["240"]["label"] == "年線" and not r["levels"]["averages"]["240"]["above"]


def test_bull_turn_two_up_days_rising_volume_buying_and_short_covering():
    closes = [20000 + i * 20 for i in range(260)]
    turnover = [4000] * 257 + [4100, 4300, 4600]
    margin = _series([4000] * 200 + [2600] * 60)                # 35% below the high, flat
    cash = [{"date": d, "foreign": 1.5e10} for d in _days(5)]
    futures = [{"date": d, "oi": v} for d, v in zip(_days(6), [-20000, -18000, -16000, -15000, -14000, -12000])]
    r = tt.evaluate(_series(closes), _series(turnover), margin, cash, futures)
    for key in ("annual", "averages", "volume", "foreignCash", "foreignFutures", "margin"):
        assert _sig(r, key)["side"] == "bull", key
    assert r["state"] == "bull"


def test_mixed_signals_are_turning_and_short_history_is_unavailable():
    closes = [20000] * 250 + [20500] * 10                       # above averages
    cash = [{"date": d, "foreign": -1e10} for d in _days(5)]   # but foreigners selling
    r = tt.evaluate(_series(closes), {}, {}, cash, [])
    assert r["state"] == "turning" and r["counts"] == {"bear": 1, "bull": 2}
    assert tt.evaluate({"2025-01-01": 1}, {}, {}, [], [])["state"] == "unavailable"


def test_endpoint_returns_the_evaluation(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from maya_sawa.api import market
    monkeypatch.setattr(tt, "load", lambda today, night=None: {"state": "bear", "signals": [], "levels": None})
    app = FastAPI(); app.include_router(market.router)
    body = TestClient(app).get("/market/dashboard/trend-turn").json()
    assert body["state"] == "bear"


def test_every_signal_has_english_detail():
    closes = [20000 + i * 20 for i in range(260)]
    r = tt.evaluate(_series(closes), _series([4000] * 257 + [4100, 4300, 4600]), _series([4000] * 200 + [2600] * 60),
                    [{"date": d, "foreign": 1e10} for d in _days(5)], [{"date": d, "oi": -5000} for d in _days(6)])
    assert len(r["signals"]) == 6 and all(s["detailEn"] for s in r["signals"])


def test_alignment_per_market():
    up = tt.alignment(_series([100 + i for i in range(260)]))
    assert up["side"] == "bull" and up["order"] == "多頭排列" and up["averages"]["240"]["label"] == "年線"
    down = tt.alignment(_series([400 - i for i in range(260)]))
    assert down["side"] == "bear" and down["order"] == "空頭排列"
    mixed = tt.alignment(_series([100 + i for i in range(250)] + [300] * 10))  # dropped below 20/60 but above 240
    assert mixed["side"] == "neutral"
    assert tt.alignment(_series([1] * 100)) is None


def test_night_session_is_shown_only_when_it_follows_the_last_close():
    levels = {"date": "2026-12-11", "averages": {"5": {"label": "週線", "level": 38438},
                                                  "60": {"label": "季線", "level": 36000}}}
    quote = {"timestamp": "2026-12-12T04:59:55+08:00", "close": 37301.0, "changePercent": 2.13}
    assert tt.night_session(quote, levels) == {"price": 37301.0, "pct": 2.13, "time": "2026-12-12T04:59",
                                               "above": ["季線"], "below": ["週線"]}
    assert tt.night_session(dict(quote, timestamp="2026-12-11T13:44:00+08:00"), levels) is None  # day session
    assert tt.night_session(dict(quote, timestamp="2026-12-11T04:59:00+08:00"), levels) is None  # the night before
    assert tt.night_session(None, levels) is None and tt.night_session(quote, None) is None


def test_intraday_index_is_shown_while_the_last_stored_close_is_older():
    levels = {"date": "2026-12-11", "averages": {"240": {"label": "年線", "level": 40146.17}}}
    quote = {"close": 37108.0, "changePercent": 0.8, "timestamp": "2026-12-14T12:10:00+08:00"}
    assert tt.intraday_session(quote, levels) == {"price": 37108.0, "pct": 0.8, "time": "2026-12-14T12:10",
                                                  "above": [], "below": ["年線"]}
    assert tt.intraday_session(dict(quote, timestamp="2026-12-11T13:30:00+08:00"), levels) is None  # already the close
    assert tt.intraday_session(None, levels) is None and tt.intraday_session(quote, None) is None


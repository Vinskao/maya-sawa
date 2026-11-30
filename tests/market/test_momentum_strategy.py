"""2026-11-30: the user's momentum + leverage rules, computed from the TAIEX's own daily bars (no hard-coded index levels)."""
from datetime import date, timedelta

from maya_sawa.services import momentum_strategy as ms


def bars(closes, volume=100.0, volumes=None):
    rows, day = [], date(2025, 1, 1)
    for i, close in enumerate(closes):
        while day.weekday() > 4: day += timedelta(days=1)
        rows.append({"date": day.isoformat(), "close": float(close), "volume": float(volumes[i] if volumes else volume)})
        day += timedelta(days=1)
    return rows


def uptrend(n=260, start=100.0, step=0.5):
    return [start + step * i for i in range(n)]


def test_moving_averages_are_the_plain_means_of_the_last_20_60_and_240_closes():
    closes = uptrend()
    out = ms.evaluate(bars(closes))
    assert round(out["ma20"], 4) == round(sum(closes[-20:]) / 20, 4)
    assert round(out["ma60"], 4) == round(sum(closes[-60:]) / 60, 4)
    assert round(out["ma240"], 4) == round(sum(closes[-240:]) / 240, 4)


def test_not_enough_history_for_the_yearly_line_gives_nothing():
    assert ms.evaluate(bars(uptrend(200))) is None


def test_days_above_the_yearly_line_count_back_from_today_each_against_that_days_own_average():
    closes = [100.0] * 250 + [90.0, 120.0, 121.0, 122.0]
    out = ms.evaluate(bars(closes))
    assert out["daysAboveYear"] == 3 and out["holdsYear"]
    assert ms.evaluate(bars(closes[:-1]))["daysAboveYear"] == 2 and not ms.evaluate(bars(closes[:-1]))["holdsYear"]


def test_range_top_is_the_highest_close_of_the_prior_10_sessions_and_a_breakout_needs_volume():
    closes = [100.0] * 250 + [110.0] * 5 + [100.0] * 4 + [111.0]
    volumes = [100.0] * 259 + [150.0]
    out = ms.evaluate(bars(closes, volumes=volumes))
    assert out["rangeTop"] == 110.0 and out["breakout"]
    assert not ms.evaluate(bars(closes, volumes=[100.0] * 260))["breakout"]          # same price, ordinary volume


def test_a_pullback_on_thin_volume_that_holds_the_monthly_line_is_confirmed():
    closes = uptrend() 
    closes[-3] = closes[-4] - 0.1                                                      # a small down day, still far above the monthly line
    volumes = [100.0] * 260
    volumes[-3] = 50.0
    assert ms.evaluate(bars(closes, volumes=volumes))["pullbackHolds"]
    volumes[-3] = 100.0
    assert not ms.evaluate(bars(closes, volumes=volumes))["pullbackHolds"]


def test_trend_up_needs_a_rising_monthly_line_and_a_close_above_the_quarterly_line():
    assert ms.evaluate(bars(uptrend()))["trendUp"]
    assert not ms.evaluate(bars(list(reversed(uptrend()))))["trendUp"]


def test_stage_adds_ten_points_per_confirmation_beyond_the_first_and_stops_at_the_cap():
    assert ms.stage(0) == 100 and ms.stage(1) == 100 and ms.stage(2) == 110 and ms.stage(3) == 120 and ms.stage(4) == 120


def test_a_close_below_the_monthly_or_yearly_line_cuts_the_leverage_even_on_a_spike_day():
    closes = uptrend() + [uptrend()[-1] * 0.9]                                           # -10% in a day, through the monthly line
    out = ms.evaluate(bars(closes))
    assert out["belowMonth"] and out["action"] == "cut-leverage" and out["level"] == "alert"


def test_a_new_20_session_closing_low_reduces_to_100_or_less():
    closes = [100.0] * 245 + [110.0] * 14 + [99.0]
    out = ms.evaluate(bars(closes))
    assert out["brokeLow"] and out["action"] in ("cut-leverage", "reduce-to-100")


def test_a_big_up_day_is_never_an_add_day_even_when_every_condition_holds():
    closes = uptrend() + [uptrend()[-1] * 1.04]
    out = ms.evaluate(bars(closes, volumes=[100.0] * 260 + [200.0]))
    assert out["spike"] and out["action"] == "hold-observe"


def test_calm_uptrend_with_confirmations_may_add_to_the_stage_and_text_carries_computed_numbers():
    out = ms.evaluate(bars(uptrend(), volumes=[100.0] * 259 + [200.0]))
    assert out["action"] in ("add", "hold-observe")
    assert f"{out['ma240']:,.0f}" in out["zh"] and f"{out['rangeTop']:,.0f}" in out["zh"]
    assert "動能策略" in out["zh"] and out["id"] == "strategy"

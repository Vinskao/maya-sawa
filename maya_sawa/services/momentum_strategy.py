"""The momentum + leverage rules (docs/MOMENTUM_STRATEGY.md, 2026-11-30), computed from the TAIEX's own daily bars.

Nothing here is a typed-in index level: the monthly / quarterly / yearly lines are the 20 / 60 / 240-session means, the range
top is the highest close of the prior 10 sessions (the recent consolidation range), the prior low is the lowest close of the prior 20. Only the rule shapes are
constants. Not investment advice: it reports which of the user's own rules the market's latest close satisfies.
Account-side rules (net asset value 10-15% off its high, cash and leverage levels) need the private portfolio and are not here.
"""
MONTH, QUARTER, YEAR = 20, 60, 240       # sessions: monthly, quarterly, yearly line
HOLD_DAYS = 3                            # closes above the yearly line before it counts as "holding" (the user's 3-5 days, first step)
RANGE_DAYS = 10                          # the range the breakout must clear
LOW_DAYS = 20                            # "previous wave low" = lowest close of this many sessions before today
VOLUME_DAYS = 20
BREAKOUT_VOLUME = 1.2                    # x the average volume
THIN_VOLUME = 0.8                        # a pullback counts as thin at or under this
PULLBACK_LOOKBACK = 5
SLOPE_DAYS = 5                           # the monthly line "turns up" when it is above where it was this many sessions ago
SPIKE_MOVE = 3.0                         # percent: a day this large is a spike day, no new exposure
STEP, BASE, CAP = 10, 100, 120           # exposure: 100% -> 110% -> 120% (the cap is the low end of the user's 120-130%)
MIN_CONFIRMED_FOR_STEP = 2               # "several conditions at once": the first step needs two confirmations


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def stage(confirmed: int) -> int:
    """Target exposure percent: 100 until two conditions hold, then +10 per further confirmation up to the cap."""
    if confirmed < MIN_CONFIRMED_FOR_STEP: return BASE
    return min(CAP, BASE + STEP * (confirmed - MIN_CONFIRMED_FOR_STEP + 1))


def evaluate(bars: list[dict]) -> dict | None:
    """bars: ascending [{date, close, volume}], the last one is today's finished session (volume 0 = unknown)."""
    if len(bars) < YEAR + 1: return None
    closes = [bar["close"] for bar in bars]
    volumes = [bar.get("volume") or 0.0 for bar in bars]
    last = len(closes) - 1
    ma = lambda n, i=last: _mean(closes[i - n + 1:i + 1])
    avg_volume = lambda i: (_mean([v for v in volumes[max(0, i - VOLUME_DAYS):i] if v]) if any(volumes[max(0, i - VOLUME_DAYS):i]) else None)
    close, prev = closes[last], closes[last - 1]
    change = (close / prev - 1) * 100

    days_above = 0
    for i in range(last, YEAR - 2, -1):
        if closes[i] > ma(YEAR, i): days_above += 1
        else: break
    range_top = max(closes[last - RANGE_DAYS:last])
    prior_low = min(closes[last - LOW_DAYS:last])
    today_avg = avg_volume(last)
    ratio = volumes[last] / today_avg if volumes[last] and today_avg else None

    holds_year = days_above >= HOLD_DAYS
    breakout = close > range_top and ratio is not None and ratio >= BREAKOUT_VOLUME
    pullback = False
    for i in range(last - PULLBACK_LOOKBACK + 1, last + 1):
        avg = avg_volume(i)
        if closes[i] < closes[i - 1] and volumes[i] and avg and volumes[i] <= THIN_VOLUME * avg and closes[i] >= ma(MONTH, i):
            pullback = True
    trend_up = ma(MONTH) > ma(MONTH, last - SLOPE_DAYS) and close > ma(QUARTER)
    below_month, below_year, broke_low = close < ma(MONTH), close < ma(YEAR), close < prior_low
    spike = abs(change) >= SPIKE_MOVE

    flags = [("站穩年線", holds_year), ("回測量縮不破月線", pullback), ("放量突破區間上緣", breakout), ("均線轉多", trend_up)]
    confirmed = sum(1 for _, ok in flags if ok)
    target = stage(confirmed)
    if below_month or below_year:
        action, level, direction = "cut-leverage", "alert", "down"
        label = "收盤跌破" + ("年線" if below_year else "月線") + "：先砍槓桿部位，隔天開盤執行"
    elif broke_low:
        action, level, direction = "reduce-to-100", "alert", "down"
        label = f"收盤跌破前一波低點：降到 {BASE}% 以下，隔天開盤執行"
    elif spike:
        action, level, direction = "hold-observe", "info", "up" if change > 0 else "down"
        label = f"{'急漲' if change > 0 else '急跌'}日（{change:+.2f}%）：不操作，續抱觀察"
    elif target > BASE:
        action, level, direction = "add", "warn", "up"
        label = f"確認 {confirmed}/{len(flags)} 項：可加碼至 {target}%（上限 {CAP}%）"
    else:
        action, level, direction = "hold-observe", "info", "up" if change >= 0 else "down"
        label = f"確認 {confirmed}/{len(flags)} 項（加碼至少需 {MIN_CONFIRMED_FOR_STEP} 項）：續抱觀察"
    marks = "、".join(f"{name}{'✓' if ok else '✗'}" for name, ok in flags)
    ma20, ma60, ma240 = ma(MONTH), ma(QUARTER), ma(YEAR)
    zh = (f"動能策略｜{label}；收 {close:,.0f}（{change:+.2f}%）；月線 {ma20:,.0f}／季線 {ma60:,.0f}／年線 {ma240:,.0f}；"
          f"站穩年線 {days_above} 天（需 {HOLD_DAYS} 天）；區間上緣 {range_top:,.0f}（近 {RANGE_DAYS} 日收盤高）；前一波低點 {prior_low:,.0f}；{marks}")
    en = (f"Momentum strategy | {action}: close {close:,.0f} ({change:+.2f}%); MA20 {ma20:,.0f} / MA60 {ma60:,.0f} / MA240 {ma240:,.0f}; "
          f"{days_above} closes above the yearly line (need {HOLD_DAYS}); range top {range_top:,.0f}; prior low {prior_low:,.0f}; {confirmed}/{len(flags)} add conditions")
    return {"id": "strategy", "href": "/stocks/", "level": level, "dir": direction, "zh": zh, "en": en, "action": action,
            "close": close, "change": change, "ma20": ma20, "ma60": ma60, "ma240": ma240, "daysAboveYear": days_above, "holdsYear": holds_year,
            "rangeTop": range_top, "priorLow": prior_low, "breakout": breakout, "pullbackHolds": pullback, "trendUp": trend_up,
            "belowMonth": below_month, "belowYear": below_year, "brokeLow": broke_low, "spike": spike, "confirmed": confirmed, "target": target}

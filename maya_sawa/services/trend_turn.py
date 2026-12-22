"""Has the Taiwan market turned from bull to bear, or bear to bull? (docs/TREND_TURN.md)

Six conditions, each judged 偏空 (bear), 偏多 (bull) or 中性 from stored public data, plus the price levels
that decide them (5/20/60/120/240-session averages, the 60-session high and low). `evaluate` is pure;
`load` reads the stored series. No order book, OHLC or breadth data is stored, so gaps, upper shadows and
the count of stocks above their averages are not judged.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
AVERAGES = {5: "週線", 20: "月線", 60: "季線", 120: "半年線", 240: "年線"}
FUTURES_SHORT_ALERT = 10_000      # foreign net short beyond this many TXF contracts is a bear condition
FUTURES_COVER_RATIO = 0.2         # net short shrinking by this share over 5 sessions counts as short covering
MARGIN_WASHOUT_RATIO = 0.3        # margin balance this far below its 1-year high counts as washed out
VERDICT_COUNT = 4                 # this many conditions on one side decides the overall state


def _avg(values: list[float], window: int) -> float | None:
    return sum(values[-window:]) / window if len(values) >= window else None


def _ordered(series: dict[str, float]) -> list[tuple[str, float]]:
    return sorted((p, float(v)) for p, v in series.items() if v is not None)


def _signal(key, name, side, detail, bear_rule, bull_rule, detail_en=""):
    return {"key": key, "name": name, "side": side, "detail": detail, "detailEn": detail_en,
            "bearRule": bear_rule, "bullRule": bull_rule}


def _levels(closes: list[tuple[str, float]]) -> dict:
    values = [v for _, v in closes]
    last_date, close = closes[-1]
    averages = {}
    for window, label in AVERAGES.items():
        level = _avg(values, window)
        if level is not None:
            averages[str(window)] = {"label": label, "level": round(level, 2),
                                     "distancePct": round((close / level - 1) * 100, 2), "above": close > level}
    recent = closes[-60:]
    high = max(recent, key=lambda row: row[1])
    low = min(recent, key=lambda row: row[1])
    return {"date": last_date, "close": close, "averages": averages,
            "high60": {"date": high[0], "level": high[1]}, "low60": {"date": low[0], "level": low[1]}}


MARKETS = (("TW_TAIEX", "台股加權", "TAIEX"), ("US_NASDAQ", "那斯達克", "Nasdaq"),
           ("US_SOX", "費城半導體", "SOX"), ("JP_NIKKEI", "日經 225", "Nikkei 225"))


def alignment(closes: dict[str, float]) -> dict | None:
    """Moving-average alignment of one index: bull above the 20/60/240-session lines, bear below all three,
    neutral otherwise; with the levels. None with too little history."""
    rows = _ordered(closes)
    if len(rows) < 240:
        return None
    lv = _levels(rows)
    avg = {int(k): v for k, v in lv["averages"].items()}
    above = [w for w in (20, 60, 240) if avg[w]["above"]]
    side = "bull" if len(above) == 3 else "bear" if not above else "neutral"
    stacked = avg[20]["level"] > avg[60]["level"] > avg[240]["level"]
    inverted = avg[20]["level"] < avg[60]["level"] < avg[240]["level"]
    return {"side": side, "date": lv["date"], "close": lv["close"], "averages": lv["averages"],
            "order": "多頭排列" if stacked else "空頭排列" if inverted else "糾結",
            "orderEn": "stacked up" if stacked else "stacked down" if inverted else "tangled"}


def evaluate(taiex: dict[str, float], turnover: dict[str, float], margin: dict[str, float],
             foreign_cash: list[dict], foreign_futures: list[dict]) -> dict:
    """{state, levels, signals[], counts}. Series are {period: value}; flow lists are oldest first."""
    closes = _ordered(taiex)
    if len(closes) < 2:
        return {"state": "unavailable", "signals": [], "levels": None, "counts": {"bear": 0, "bull": 0}}
    levels = _levels(closes)
    close = levels["close"]
    avg = {int(k): v for k, v in levels["averages"].items()}
    signals = []

    # 1. 年線
    if 240 in avg:
        y = avg[240]
        signals.append(_signal("annual", "年線", "bull" if y["above"] else "bear",
                               f"收盤 {close:,.0f}，年線 {y['level']:,.0f}（{y['distancePct']:+.1f}%）",
                               "收盤跌破年線", "收盤站回年線之上",
                               f"Close {close:,.0f}, 240-day line {y['level']:,.0f} ({y['distancePct']:+.1f}%)"))

    # 2. 均線排列：月線、季線、年線
    keys = [w for w in (20, 60, 240) if w in avg]
    if keys:
        above = [w for w in keys if avg[w]["above"]]
        side = "bull" if len(above) == len(keys) else "bear" if not above else "neutral"
        names = "、".join(avg[w]["label"] for w in keys)
        detail = (f"站上{names}" if side == "bull" else f"跌破{names}" if side == "bear"
                  else "站上" + "、".join(avg[w]["label"] for w in above) + "，其餘仍在下方")
        en = {20: "20-day", 60: "60-day", 240: "240-day"}
        detail_en = (f"above the {', '.join(en[w] for w in keys)} lines" if side == "bull"
                     else f"below the {', '.join(en[w] for w in keys)} lines" if side == "bear"
                     else f"above the {', '.join(en[w] for w in above)} line(s) only")
        signals.append(_signal("averages", "均線排列", side, detail,
                               "跌破月線、季線與年線", "同時站上月線、季線與年線", detail_en))

    # 3. 量價
    volume = dict(_ordered(turnover))
    days = [(p, v, volume.get(p)) for p, v in closes[-21:]]
    if len(days) >= 3 and all(t is not None for _, _, t in days[-3:]):
        (_, c0, t0), (_, c1, t1), (_, c2, t2) = days[-3:]
        known = [t for _, _, t in days[:-1] if t is not None]
        average20 = sum(known[-20:]) / len(known[-20:]) if known else None
        if c2 > c1 > c0 and t2 > t1 > t0:
            side, detail, detail_en = "bull", "連兩日上漲，量能連兩日放大", "two up days with rising volume"
        elif c2 > c1 and average20 and t2 < average20:
            side = "bear"
            detail = f"上漲但成交 {t2:,.0f} 億低於 20 日均量 {average20:,.0f} 億（反彈量縮）"
            detail_en = f"up, but turnover NT${t2 / 10:,.0f}B is below the 20-day average NT${average20 / 10:,.0f}B"
        else:
            change = (c2 / c1 - 1) * 100
            ratio = f"，成交為 20 日均量的 {t2 / average20:.0%}" if average20 else ""
            side, detail = "neutral", f"今日 {change:+.2f}%{ratio}"
            detail_en = f"today {change:+.2f}%" + (f", turnover {t2 / average20:.0%} of the 20-day average" if average20 else "")
        signals.append(_signal("volume", "量價", side, detail,
                               "反彈時量能萎縮", "連兩日上漲且量能溫和放大", detail_en))

    # 4. 外資現貨（近 5 日）
    cash = [p for p in foreign_cash if isinstance(p.get("foreign"), (int, float))][-5:]
    if len(cash) >= 3:
        sells = sum(1 for p in cash if p["foreign"] < 0)
        total = sum(p["foreign"] for p in cash) / 1e8
        side = "bear" if sells >= 3 and total < 0 else "bull" if sells <= len(cash) - 3 and total > 0 else "neutral"
        signals.append(_signal("foreignCash", "外資現貨", side,
                               f"近 {len(cash)} 日 {len(cash) - sells} 買 {sells} 賣，累計 {total:+,.0f} 億",
                               "外資連續賣超", "外資現貨轉為買超",
                               f"{len(cash) - sells} buy / {sells} sell days of {len(cash)}, net NT${total / 10:+,.1f}B"))

    # 5. 外資台指期淨未平倉
    oi = [p["oi"] for p in foreign_futures if isinstance(p.get("oi"), (int, float))]
    if oi:
        now, before = oi[-1], oi[-6] if len(oi) >= 6 else oi[0]
        covering = now < 0 and before < 0 and abs(now) <= abs(before) * (1 - FUTURES_COVER_RATIO)
        if now > 0 or covering:
            side = "bull"
        elif now <= -FUTURES_SHORT_ALERT:
            side = "bear"
        else:
            side = "neutral"
        position = f"淨{'多' if now > 0 else '空'}單 {abs(now):,.0f} 口"
        trend = f"（5 日前 {before:+,.0f}）" if len(oi) > 1 else ""
        signals.append(_signal("foreignFutures", "外資期貨", side, position + trend,
                               f"淨空單維持 {FUTURES_SHORT_ALERT:,} 口以上", "淨空單明顯回補或轉為淨多",
                               f"net {'long' if now > 0 else 'short'} {abs(now):,.0f} contracts" + (f" (5 sessions ago {before:+,.0f})" if len(oi) > 1 else "")))

    # 6. 融資餘額
    balance = _ordered(margin)
    if len(balance) >= 6:
        year = [v for p, v in balance if p >= (date.fromisoformat(balance[-1][0]) - timedelta(days=365)).isoformat()]
        peak, now_b, before_b = max(year), balance[-1][1], balance[-6][1]
        drawdown = 1 - now_b / peak if peak else 0
        price_before = dict(closes).get(balance[-6][0])
        if drawdown >= MARGIN_WASHOUT_RATIO and now_b <= before_b:
            side = "bull"
        elif now_b > before_b and price_before and close < price_before:
            side = "bear"
        else:
            side = "neutral"
        signals.append(_signal("margin", "融資", side,
                               f"餘額 {now_b:,.0f} 億，距一年高點 {peak:,.0f} 億 {-drawdown:+.0%}，5 日 {now_b - before_b:+,.0f} 億",
                               "指數下跌但融資不減反增", "融資自高點減少逾三成且不再增加",
                               f"balance NT${now_b / 10:,.0f}B, {-drawdown:+.0%} from the 1-year high, 5-day {(now_b - before_b) / 10:+,.1f}B"))

    bear = sum(1 for s in signals if s["side"] == "bear")
    bull = sum(1 for s in signals if s["side"] == "bull")
    state = "bear" if bear >= VERDICT_COUNT else "bull" if bull >= VERDICT_COUNT else "turning"
    return {"state": state, "levels": levels, "signals": signals, "counts": {"bear": bear, "bull": bull},
            "verdictCount": VERDICT_COUNT}


def night_session(quote: dict | None, levels: dict | None) -> dict | None:
    """The TAIEX futures night session that followed the last index close, shown beside the card. It is a futures
    price, so it is compared with the averages for reference only and never changes a condition."""
    try:
        stamp = datetime.fromisoformat(str(quote["timestamp"])).astimezone(TAIPEI)
        price, pct = float(quote["close"]), float(quote["changePercent"])
        close_day = date.fromisoformat(levels["date"])
    except (KeyError, TypeError, ValueError):
        return None
    if 5 <= stamp.hour < 15 or stamp <= datetime(close_day.year, close_day.month, close_day.day, 15, tzinfo=TAIPEI):
        return None
    averages = levels["averages"].values()
    return {"price": price, "pct": pct, "time": stamp.strftime("%Y-%m-%dT%H:%M"),
            "above": [a["label"] for a in averages if price >= a["level"]],
            "below": [a["label"] for a in averages if price < a["level"]]}


def intraday_session(quote: dict | None, levels: dict | None) -> dict | None:
    """Today's index while the stored closes end earlier. Shown beside the card; conditions stay on closes."""
    try:
        stamp = datetime.fromisoformat(str(quote["timestamp"])).astimezone(TAIPEI)
        price, pct = float(quote["close"]), float(quote["changePercent"])
        close_day = date.fromisoformat(levels["date"])
    except (KeyError, TypeError, ValueError):
        return None
    if stamp.date() <= close_day:
        return None
    averages = levels["averages"].values()
    return {"price": price, "pct": pct, "time": stamp.strftime("%Y-%m-%dT%H:%M"),
            "above": [a["label"] for a in averages if price >= a["level"]],
            "below": [a["label"] for a in averages if price < a["level"]]}


def market_row(code: str, name: str, name_en: str, closes: dict[str, float], recent: dict | None) -> dict | None:
    """One index with its alignment. `recent` (services/price_fallback.py) adds the days the six-hourly series lacks and,
    for a session still trading, its latest price with the time of that price."""
    bars = {bar["date"]: bar["close"] for bar in (recent or {}).get("bars") or []}
    found = alignment({**closes, **bars})
    if not found:
        return None
    stamp = ((recent or {}).get("quote") or {}).get("timestamp")
    live = False
    if stamp:
        from .price_fallback import CLOSES, INDICES, ZONES
        zone = INDICES[code][0]
        local = datetime.fromisoformat(stamp).astimezone(ZoneInfo(ZONES[zone]))
        live = (local.hour, local.minute) < CLOSES[zone]
    return {"code": code, "name": name, "nameEn": name_en, **found, "quotedAt": stamp, "live": live, "source": (recent or {}).get("source")}


def load(today: date, night_quote: dict | None = None) -> dict:
    """Read the stored series and flows, then evaluate."""
    from . import foreign_flow, institutional_total
    from ..databases.market_fundamentals_db import market_fundamentals_db
    from .market_macro import _macro_local_cache

    def series(code):
        cached = _macro_local_cache.get(f"series:{code}") or {}
        return {row["period"]: row["value"] for row in cached.get("history") or []}

    from .price_fallback import INDICES, get_price_fallback
    recent = get_price_fallback().read([(INDICES[code][0], code) for code, *_ in MARKETS if code in INDICES])
    markets = [row for row in (market_row(code, name, name_en, series(code), recent.get((INDICES[code][0], code)) if code in INDICES else None)
                               for code, name, name_en in MARKETS) if row]
    result = evaluate(series("TW_TAIEX"), series("TW_MARKET_TURNOVER"), series("TW_MARGIN_BALANCE"),
                      institutional_total.recent_points(today, 14), foreign_flow.recent_points(today, 21))
    result["markets"] = markets
    result["night"] = night_session(night_quote, result.get("levels"))
    stored = market_fundamentals_db.quote_snapshots([{"productType": "index", "code": "TAIEX"}])
    result["intraday"] = intraday_session(stored[0] if stored else None, result.get("levels"))
    result["missing"] = ["個股廣度（站上均線家數）", "K 線型態（跳空、上影線）"]
    return result

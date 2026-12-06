"""Foreign and trust TAIEX-futures net trading, worded as more / less than before (docs/INTRADAY_ALERTS.md)."""
from datetime import date, timedelta

SOURCE = "taifex:futures-institutional"


def _verdict(name, today, history):
    previous = history[-1] if history else None
    head = f"{name}{'買超' if today > 0 else '賣超' if today < 0 else '持平'}"
    amount = f" {abs(today):,.0f} 口" if today else ""
    vs_day = ""
    if previous is not None:
        if today > 0 and previous < 0:
            vs_day = "由前一日賣超轉為買超"
        elif today < 0 < previous:
            vs_day = "由前一日買超轉為賣超"
        elif today > 0:
            vs_day = "比前一日多買" if today > previous else "比前一日少買"
        elif today < 0:
            vs_day = "比前一日多賣" if today < previous else "比前一日少賣"
        else:
            vs_day = "與前一日相同" if previous == 0 else ("比前一日少買" if previous > 0 else "比前一日少賣")
    vs_avg = ""
    recent = history[-5:]
    if recent:
        average = sum(recent) / len(recent)
        vs_avg = "高於近五日平均" if today > average else "低於近五日平均" if today < average else "與近五日平均相當"
    return head, amount, "，".join(part for part in (vs_day, vs_avg) if part)


def describe(points):
    """points: oldest to newest [{date, foreign, trust}]. Returns (reading, spoken), or None without a complete latest day."""
    complete = [p for p in points if isinstance(p.get("foreign"), (int, float)) and isinstance(p.get("trust"), (int, float))]
    if not complete:
        return None
    latest, before = complete[-1], complete[:-1]
    lines_read, lines_spoken = [], []
    for name, key in (("外資", "foreign"), ("投信", "trust")):
        head, amount, compare = _verdict(name, latest[key], [p[key] for p in before])
        lines_read.append(f"{head}{amount}" + (f"：{compare}。" if compare else "。"))
        lines_spoken.append(f"{head}" + (f"，{compare}。" if compare else "。"))
    foreign, trust = latest["foreign"], latest["trust"]
    sync = "兩邊同步買超。" if foreign > 0 and trust > 0 else "兩邊同步賣超。" if foreign < 0 and trust < 0 else "兩邊分歧。"
    month, day = latest["date"][5:7].lstrip("0"), latest["date"][8:10].lstrip("0")
    reading = f"台指期法人（{month}/{day}）\n" + "\n".join(lines_read) + "\n" + sync
    spoken = "台指期法人方面。" + "".join(lines_spoken) + sync
    return reading, spoken


def recent_points(today: date, days: int = 14):
    """Collected TAIFEX rows for TXF, oldest to newest; empty when the database is unavailable."""
    from ..databases.market_history_db import market_history_db
    rows = market_history_db.history("TXF", today - timedelta(days=days), today, [SOURCE]).get("points") or []
    return [{"date": r["date"], "foreign": (r["sources"].get(SOURCE) or {}).get("foreign_net_trade_contracts"),
             "trust": (r["sources"].get(SOURCE) or {}).get("trust_net_trade_contracts")} for r in rows]


FRESH_DAYS = 4


def _fresh(today: date, points):
    return bool(points) and (today - date.fromisoformat(points[-1]["date"])).days <= FRESH_DAYS


def combined(today: date, cash_points, futures_points):
    """(reading, spoken) with the cash market first, then the TAIFEX futures; a side that is missing or older than
    FRESH_DAYS is left out, and None when neither is left."""
    from . import institutional_total
    parts = []
    if _fresh(today, cash_points):
        parts.append(institutional_total.describe(cash_points))
    if _fresh(today, futures_points):
        parts.append(describe(futures_points))
    parts = [part for part in parts if part]
    if not parts:
        return None
    return "\n\n".join(r for r, _ in parts), "".join(sp for _, sp in parts)


def current(today: date):
    """combined() from the stored data; a source that fails to load only drops its own side."""
    import logging
    from . import institutional_total
    sides = []
    for load in (institutional_total.recent_points, recent_points):
        try:
            sides.append(load(today))
        except Exception:
            logging.getLogger(__name__).warning("Foreign flow side unavailable: %s", getattr(load, "__name__", load), exc_info=True)
            sides.append([])
    return combined(today, *sides)

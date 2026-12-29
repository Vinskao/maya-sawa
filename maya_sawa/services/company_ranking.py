"""Two scores for every tracked company: how good the business is for the long run, and what today's price buys (docs/COMPANY_RANKING.md).

Companies of different industries and countries stand in one list, so only figures that mean the same everywhere are used, from one
source, as ratios without a currency. A figure becomes "better than x% of the tracked companies"; a score is the plain average of its
four figures. Nothing here is written by AI and nothing says buy or sell. The comparison group is always the public tracking lists: a
holding that is on none of them is scored against that same group and is only listed for people who may see the holdings.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right

LONG, NOW = ("return", "growth", "cash", "safety"), ("earnings", "cashYield", "growthPrice", "revision")
NEEDED = 3            # of the four figures; below that there is no score rather than a guess
FEW_ANALYSTS = 3
VERY_LOW_PE = 5         # the market pays so little that it expects these profits to end, e.g. memory makers at the top of their cycle
SECTORS = {
    "Technology": "科技", "Communication Services": "通訊服務", "Consumer Cyclical": "非必需消費", "Consumer Defensive": "必需消費",
    "Industrials": "工業", "Healthcare": "醫療", "Financial Services": "金融", "Energy": "能源", "Basic Materials": "原物料",
    "Real Estate": "不動產", "Utilities": "公用事業",
}


def _raw(value):
    value = value.get("raw") if isinstance(value, dict) else value
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf") else None


def _over(top, bottom):
    return top / bottom if top is not None and bottom is not None and bottom > 0 else None


def _percent(value):
    return None if value is None else round(value * 100, 1)


def read_company(payload: dict) -> dict | None:
    """The figures of one Yahoo quoteSummary answer; what is not stated is None, never 0."""
    result = ((payload.get("quoteSummary") or {}).get("result") or [None])[0] or {}
    money, detail, profile = (result.get(name) or {} for name in ("financialData", "summaryDetail", "assetProfile"))
    price, value = _raw(money.get("currentPrice")), _raw(detail.get("marketCap"))
    if not price or not value:
        return None
    years = {row.get("period"): row for row in (result.get("earningsTrend") or {}).get("trend") or []}
    eps = lambda period: _raw((years.get(period, {}).get("earningsEstimate") or {}).get("avg"))
    sales = lambda period: _raw((years.get(period, {}).get("revenueEstimate") or {}).get("growth"))
    trend = years.get("+1y", {}).get("epsTrend") or {}
    traded, reported = detail.get("currency"), money.get("financialCurrency")
    # An ADR is priced in dollars and reports in its own currency: a ratio of the two would be nonsense.
    this, following = (eps("0y"), eps("+1y")) if (trend.get("epsTrendCurrency") or reported) == traded else (None, None)
    before = _raw(trend.get("90daysAgo")) or None      # Yahoo writes 0.0 for "none"
    free, revenue = _raw(money.get("freeCashflow")), _raw(money.get("totalRevenue"))
    cash, debt = _raw(money.get("totalCash")), _raw(money.get("totalDebt"))
    growing = [sales("0y"), sales("+1y")]
    expected = None not in growing and min(growing) > -1
    growth = ((1 + growing[0]) * (1 + growing[1])) ** .5 - 1 if expected else _raw(money.get("revenueGrowth"))
    pe = _over(price, following)
    rise = following / this - 1 if this and following is not None and this > 0 else None
    analysts = _raw((years.get("+1y", {}).get("earningsEstimate") or {}).get("numberOfAnalysts"))
    return {
        "price": price, "currency": traded, "sector": profile.get("sector"),
        "return": _percent(_raw(money.get("returnOnAssets"))), "growth": _percent(growth), "growthExpected": expected,
        "cash": _percent(_over(free, revenue)), "safety": _percent(_over(cash - debt if None not in (cash, debt) else None, revenue)),
        "earnings": _percent(following / price) if following is not None else None, "pe": round(pe, 1) if pe else None,
        "cashYield": _percent(free / value) if free is not None and traded == reported else None,
        "growthPrice": round(rise * 100 / pe, 2) if rise is not None and pe else None, "epsGrowth": _percent(rise),
        "revision": _percent((following - before) / abs(before)) if following is not None and before else None,
        "analysts": int(analysts) if analysts else None,
    }


def _better_than(value: float, group: list[float]) -> int:
    """How many of the others it beats, in percent; ties count half."""
    others = len(group) - 1 if group[bisect_left(group, value):bisect_right(group, value)] else len(group)
    below, equal = bisect_left(group, value), bisect_right(group, value) - bisect_left(group, value)
    return round((below + max(0, equal - 1) / 2) / others * 100) if others > 0 else 50


def score(companies: list[dict], group: set[str] | None = None) -> list[dict]:
    """Adds ranks, long, now, both, kind and place. `group`: record codes everybody is compared with (default: all)."""
    members = [one for one in companies if group is None or one["recordCode"] in group]
    known = {key: sorted(one["figures"][key] for one in members if one["figures"].get(key) is not None) for key in LONG + NOW}
    found = []
    for one in companies:
        ranks = {key: _better_than(one["figures"][key], known[key]) for key in LONG + NOW if one["figures"].get(key) is not None and known[key]}
        average = lambda keys: round(sum(ranks[k] for k in keys if k in ranks) / sum(k in ranks for k in keys)) if sum(k in ranks for k in keys) >= NEEDED else None
        long, now = average(LONG), average(NOW)
        both = round((long + now) / 2) if None not in (long, now) else None
        kind = None if both is None else ("both" if now >= 50 else "good") if long >= 50 else "cheap" if now >= 50 else "neither"
        figures = one["figures"]
        flags = [name for name, on in (("falling", (figures.get("epsGrowth") or 0) < 0), ("fewAnalysts", 0 < (figures.get("analysts") or 0) < FEW_ANALYSTS),
                                       ("veryLow", 0 < (figures.get("pe") or 0) < VERY_LOW_PE),
                                       ("loss", figures.get("earnings") is not None and figures["earnings"] <= 0)) if on]
        found.append({**one, "ranks": ranks, "long": long, "now": now, "both": both, "kind": kind, "flags": flags})
    found.sort(key=lambda one: (one["both"] is None, -(one["both"] or 0), -(one["long"] or 0), one["recordCode"]))
    return found

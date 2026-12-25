"""Data cards: tables of the site that say something on their own, each made into one snapshot that can be shared and posted.

Pure rules (docs/SHARE_CARDS.md): `KINDS` lists every card; a builder gets the public data that is already in the database and
returns the finished card, or None when there is not enough to say. Reading is share_card_sources.py, posting social/card_promo.py.
A card holds dated numbers, so it names the day of its data and is never changed after it was made.
"""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from . import volume_rank

TAIPEI, NEW_YORK = ZoneInfo("Asia/Taipei"), ZoneInfo("America/New_York")
ISSUE = r"[A-Za-z0-9][A-Za-z0-9-]{3,31}"
NODES = json.loads((Path(__file__).resolve().parents[2] / "config" / "macro-node-names.json").read_text(encoding="utf-8"))
NODES_EN = {
    "CORE-INFLATION": "Core inflation", "PRODUCER-PRICES": "Producer prices", "OIL": "Oil", "FED-POLICY": "Fed policy rate and SOFR",
    "YIELD-CURVE": "Treasury yield curve", "CURVE-SPREAD": "Curve spreads", "REAL-YIELD": "Real yield and breakeven inflation",
    "GLOBAL-RATES": "ECB and UK policy rates", "GOLD": "Gold", "NET-LIQUIDITY": "Fed balance sheet and net liquidity",
    "TGA-RRP": "Treasury account and reverse repo", "GLOBAL-M2": "Global money supply (M2)", "TW-M1B-M2": "Taiwan M1B vs M2",
    "PAYROLLS": "Nonfarm payrolls", "LABOR-SLACK": "Unemployment rates (U.S., Taiwan)", "JOBLESS-CLAIMS": "Initial jobless claims",
    "RETAIL-SALES": "U.S. retail sales", "CREDIT-SPREADS": "Corporate credit spreads", "DELINQUENCY": "Bank delinquencies and charge-offs",
    "FIN-STRESS": "Financial stress indexes", "TW-TRADE": "Taiwan exports and imports", "DOLLAR-INDEX": "U.S. Dollar Index",
    "YEN-CARRY": "Yen and the carry trade", "KOREA-TRADE": "Korea exports and imports",
}
SEGMENTS = {"foundry": ("晶圓代工", "Foundry"), "memory": ("記憶體", "Memory"), "packaging": ("先進封裝", "Packaging"), "abf": ("ABF 載板", "ABF substrates"),
            "ccl_pcb": ("PCB 與銅箔基板", "PCB and laminates"), "ai_software": ("AI 軟體", "AI software"), "thermal": ("散熱", "Cooling"),
            "optical": ("光通訊", "Optical"), "odm": ("伺服器組裝", "Server assembly"), "csp": ("雲端業者", "Cloud providers"), "cpo": ("共封裝光學", "Co-packaged optics"),
            "macro": ("總體經濟", "Macro")}
SECTORS_EN = {"power": "Power equipment", "optics": "AI optics", "memory": "Memory", "cooling": "Cooling and data-centre power",
              "ai-server": "AI servers", "ai-chips": "AI chips and leading-edge foundry"}
WEEKDAYS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def t(zh, en=None, tone=None) -> dict:
    return {"zh": str(zh), "en": str(zh if en is None else en), **({"tone": tone} if tone else {})}


def signed(value: float, digits=1, unit="%") -> dict:
    """A change with its sign; the colours follow the Taiwan market (up is red)."""
    value = round(value, digits)
    return t(f"{value:+,.{digits}f}{unit}" if value else f"0{unit}", tone="up" if value > 0 else "down" if value < 0 else None)


def column(zh, en, number=False, wide=False, zh_only=False) -> dict:
    return {"zh": zh, "en": "" if zh_only else en, **({"number": True} if number else {}), **({"wide": True} if wide else {}), **({"zhOnly": True} if zh_only else {})}


def stock(name, code) -> dict:
    return t(f"{name} {code}" if name and name != code else code)


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def card(kind, issue, as_of, title, lead, columns, rows, note, source, hook, lines, closing, dated=None) -> dict:
    """`hook`, `lines` and `closing` are the post: the same facts, for somebody who does not click. `dated` is printed on the card:
    the last day or period of the data, or the day a list was put together."""
    found = next(item for item in KINDS if item.id == kind)
    return {"kind": kind, "issue": issue, "revision": found.revision, "asOf": as_of, "researcher": found.researcher, "more": found.more, "dated": dated or until(as_of), "title": title, "lead": lead,
            "columns": columns, "rows": rows, "note": note, "source": source, "post": {"hook": hook, "lines": lines, "closing": closing}}


def until(period) -> dict:
    return t(f"資料到 {period}", f"Data to {period}")


def compiled(day) -> dict:
    return t(f"整理於 {day}", f"Compiled {day}")


# ---- the market this week (Maya) ----

def volume_week(data, now):
    """Which stocks traded one of their ten busiest days of the past year this week. The rank is the site's own (volume_rank.py)."""
    stocks = [(code, name, rows) for code, name, rows in data["volumes"] if len(rows) > volume_rank.MIN_HISTORY_DAYS]
    if not stocks:
        return None
    last = max(rows[-1][0] for *_, rows in stocks)
    if sum(rows[-1][0] == last for *_, rows in stocks) < .9 * len(stocks):
        return None   # the exchange files of that day are still coming in
    day = date.fromisoformat(last)
    found = []
    for code, name, rows in stocks:
        busy = [item for item in volume_rank.week_summary(rows, day + timedelta(days=1), monday(day), None) if item["flag"]]
        if busy:
            found.append((min(item["rank"] for item in busy), -len(busy), code, name, busy))
    if len(found) < 3:
        return None
    found.sort()
    weekday = lambda item: WEEKDAYS_EN[date.fromisoformat(item["date"]).weekday()]
    rows = [[stock(name, code), t("、".join(f"{item['weekday']}第 {item['rank']}" for item in busy), ", ".join(f"{weekday(item)} #{item['rank']}" for item in busy)),
             t(f"第 {best} 名", f"#{best}")] for best, _, code, name, busy in found]
    return card("volume-week", last, last, t("本週哪些股票爆大量", "This week's volume spikes"),
                t(f"本站追蹤的 {len(stocks)} 檔台股，{len(found)} 檔擠進近一年前 10 大量。",
                  f"Of the {len(stocks)} Taiwan stocks this site follows, {len(found)} had one of their ten busiest days of the past year this week."),
                [column("股票", "Stock"), column("這週哪幾天排進前 10", "Days in the top 10", wide=True), column("最高名次", "Best rank", number=True)], rows,
                t("名次是跟同一檔股票自己近一年的每日成交量比。大量代表很多人在換手，不代表會漲或會跌。",
                  "Each day is ranked against the same stock's own past year. Heavy volume means many shares changed hands; it does not say which way the price goes."),
                t("證交所、櫃買中心日成交量", "TWSE and TPEx daily volume"),
                f"這週有 {len(found)} 檔股票，成交量擠進自己近一年的前 10 名。", [f"{row[0]['zh']}：{row[1]['zh']}" for row in rows],
                "大量代表很多人在換手，不代表會漲。完整名單：")


def strong_tw(data, now):
    rows = data["tw_watch"]
    if not rows:
        return None
    last = max(row["lastStrong"] for row in rows)
    found = sorted((row for row in rows if row["lastStrong"] >= monday(date.fromisoformat(last)).isoformat()), key=lambda row: -row["pct"])
    if len(found) < 3:
        return None
    table = [[stock(row["name"], row["symbol"]), signed(row["pct"]), t(f"{row['turnover'] / 1e8:,.0f} 億", f"NT${row['turnover'] / 1e9:,.1f}B"), t(row["lastStrong"][5:].replace("-", "/"))]
             for row in found]
    return card("strong-tw", last, last, t("本週台股強勢股", "Taiwan's strong stocks this week"),
                t("條件只有兩個：單日漲 5% 以上，而且成交額超過 5 億元。", "Two conditions only: up 5% or more in a day, with more than NT$500 million traded."),
                [column("股票", "Stock"), column("單日漲幅", "Day's gain", number=True), column("成交額", "Turnover", number=True), column("日期", "Date", number=True)], table,
                t("清單最多放 25 檔，10 天內沒有再轉強就移除。已經漲上去的，不代表還會再漲。",
                  "The list holds 25 stocks at most and drops one after ten quiet days. A stock that has risen need not keep rising."),
                t("Yahoo 股市排行（上市、上櫃）", "Yahoo Taiwan rankings (listed and OTC)"),
                "這週誰最強？條件只有兩個：單日漲 5% 以上，成交額超過 5 億。", [f"{row[0]['zh']}：{row[1]['zh']}，成交 {row[2]['zh']}" for row in table],
                "漲上去的不代表還會再漲。完整名單：")


def strong_us(data, now):
    """Moves seen since Monday's opening bell; a reading before the bell still shows the session before."""
    start = datetime.combine(monday(now.astimezone(NEW_YORK).date()), datetime.min.time(), NEW_YORK) + timedelta(hours=9, minutes=30)
    found, last = [], None
    for row in data["us_watch"]:
        best = None
        for reason in row.get("reasons") or []:
            size, at = re.search(r"\+([\d.]+)%", reason.get("detail") or ""), datetime.fromisoformat(reason["at"]).astimezone(NEW_YORK)
            if reason.get("kind") == "strong" and size and at >= start:
                best, last = max(best or 0, float(size[1])), max(last or at, at)
        if best:
            found.append((best, row["symbol"], re.sub(r",? (Inc\.?|PBC|Corporation|Corp\.?|Company|Co\.?|Ltd\.?|plc|N\.V\.)$", "", row["name"].strip()).rstrip(",")))
    if len(found) < 3:
        return None
    found.sort(key=lambda item: (-item[0], item[1]))
    table = [[t(f"{name} {symbol}"), signed(best)] for best, symbol, name in found]
    return card("strong-us", last.date().isoformat(), last.date().isoformat(), t("本週美股強勢股", "Strong U.S. stocks this week"),
                t("單日漲 5% 以上、市值 100 億美元以上的公司。", "Companies worth more than US$10 billion that rose 5% or more in one day."),
                [column("公司", "Company", wide=True), column("最大單日漲幅", "Biggest day", number=True)], table,
                t("清單每個交易日更新，10 天內沒有再轉強就移除。已經漲上去的，不代表還會再漲。",
                  "The list is updated every trading day and drops a stock after ten quiet days. A stock that has risen need not keep rising."),
                t("Yahoo Finance 漲幅排行", "Yahoo Finance gainers"),
                "市值百億美元以上的公司，這週誰單日漲最多？", [f"{row[0]['zh']}：{row[1]['zh']}" for row in table], "漲上去的不代表還會再漲。完整名單：")


def institutional_week(data, now):
    points = data["institutional"][-5:]
    if len(points) < 5:
        return None
    last, billions = points[-1]["date"], lambda value: signed(value / 1e8, 0, " 億")
    money = lambda value: {**billions(value), "en": f"{value / 1e9:+,.1f}B"}
    table = [[t(point["date"][5:].replace("-", "/")), *[money(point[who]) for who in ("foreign", "trust", "dealer", "total")]] for point in reversed(points)]
    sums = {who: sum(point[who] for point in points) for who in ("foreign", "trust", "dealer", "total")}
    table.append([t("五天合計", "Five days"), *[money(sums[who]) for who in ("foreign", "trust", "dealer", "total")]])
    verb = lambda value: "買超" if value > 0 else "賣超"
    return card("institutional-week", last, last, t("三大法人這週買了還是賣了", "Did institutions buy or sell this week?"),
                t(f"最近五個交易日，外資合計{verb(sums['foreign'])} {abs(sums['foreign']) / 1e8:,.0f} 億元。",
                  f"Over the last five sessions foreign investors were net {'buyers' if sums['foreign'] > 0 else 'sellers'} of NT${abs(sums['foreign']) / 1e9:,.1f} billion."),
                [column("日期", "Date"), *[column(zh, en, number=True) for zh, en in (("外資", "Foreign"), ("投信", "Trusts"), ("自營商", "Dealers"), ("合計", "Total"))]], table,
                t("只算集中市場的現貨。外資常常一手買股票、一手放空期貨避險，只看買賣超會少看一半。",
                  "Cash market only. Foreign investors often hedge with futures, so this is half of the picture."),
                t("證交所三大法人買賣金額", "TWSE institutional trading"),
                f"外資這五天{verb(sums['foreign'])} {abs(sums['foreign']) / 1e8:,.0f} 億，投信{verb(sums['trust'])} {abs(sums['trust']) / 1e8:,.0f} 億。",
                [f"{row[0]['zh']}：外資 {row[1]['zh']}、投信 {row[2]['zh']}" for row in table[:-1]], "只看現貨會少看一半，外資也會用期貨避險。整張表：")


def market_levels(data, now):
    markets = [item for item in (data["trend"] or {}).get("markets", []) if item.get("averages") and not item.get("live")]
    if len(markets) < 3:
        return None
    last = max(item["date"] for item in markets)
    table = [[t(item["name"], item["nameEn"]), t(f"{item['close']:,.0f}"), *[signed(item["averages"][span]["distancePct"]) for span in ("20", "60", "240")]] for item in markets]
    below = sum(item["averages"]["240"]["distancePct"] < 0 for item in markets)
    return card("market-levels", last, last, t("四個指數離年線多遠", "How far four indexes are from their one-year average"),
                t(f"{len(markets)} 個指數裡，有 {below} 個在年線下面。", f"{below} of {len(markets)} indexes are below their 240-session average."),
                [column("指數", "Index"), column("收盤", "Close", number=True), column("離月線", "vs 20-day", number=True), column("離季線", "vs 60-day", number=True), column("離年線", "vs 240-day", number=True)], table,
                t("正數是在均線上面，負數是在下面。離得很遠不代表馬上會回來。", "Positive means above the average. A large gap does not have to close soon."),
                t("證交所、Yahoo Finance 日收盤", "TWSE and Yahoo Finance daily closes"),
                f"台股、那斯達克、費半、日經，{len(markets)} 個指數有 {below} 個在年線下面。",
                [f"{row[0]['zh']} {row[1]['zh']}：離年線 {row[4]['zh']}" for row in table], "離月線、季線多遠，也在同一張表：")


SIDES = {"bear": t("偏空", "Bearish", "down"), "bull": t("偏多", "Bullish", "up")}


def trend_six(data, now):
    trend = data["trend"] or {}
    signals, levels = trend.get("signals") or [], trend.get("levels") or {}
    if len(signals) < 3 or not levels.get("date"):
        return None
    bear, bull = trend["counts"].get("bear", 0), trend["counts"].get("bull", 0)
    english = {"annual": "One-year average", "averages": "Moving averages", "volume": "Price and volume", "foreignCash": "Foreign cash buying",
               "foreignFutures": "Foreign futures", "margin": "Margin loans"}
    table = [[t(item["name"], english.get(item["key"], item["key"])), SIDES.get(item["side"], t("中性", "Neutral")), t(item["detail"], item.get("detailEn") or "—")] for item in signals]
    return card("trend-six", levels["date"], levels["date"], t("台股現在偏多還是偏空", "Is Taiwan's market leaning up or down?"),
                t(f"六個條件：{bear} 個偏空、{bull} 個偏多。同一邊達到 {trend.get('verdictCount', 4)} 個才算轉向。",
                  f"Six conditions: {bear} bearish, {bull} bullish. A turn needs {trend.get('verdictCount', 4)} on the same side."),
                [column("條件", "Condition"), column("判讀", "Reading"), column("依據", "Why", wide=True)], table,
                t("條件成立只代表達到門檻，不預測明天漲跌。", "A condition only says its threshold is met. It does not predict tomorrow."),
                t("證交所、期交所", "TWSE and TAIFEX"), f"台股現在偏多還是偏空？六個條件，{bear} 個偏空、{bull} 個偏多。",
                [f"{row[0]['zh']}：{row[1]['zh']}" for row in table], "每一項的依據寫在表裡：")


# ---- the economy (Chen Tzu-ching) ----

def points_of(data, code) -> list[tuple[str, float]]:
    """Months the source left empty (BLS writes "-") are not there at all, so nothing is worked out from them."""
    return [(row["period"], float(row["value"])) for row in (data["macro"].get(code) or {}).get("history", []) if re.fullmatch(r"-?[\d.]+(e-?\d+)?", str(row["value"]))]


def back(points, days) -> float | None:
    """The last value at least `days` before the newest one."""
    limit = (date.fromisoformat(points[-1][0]) - timedelta(days=days)).isoformat()
    return next((value for period, value in reversed(points) if period <= limit), None)


THERMOMETER = (
    ("TW_VIX", "台灣恐慌指數（估算）", "Taiwan VIX (estimated)", "", 1, "30 以上是恐慌", "Above 30 is panic"),
    ("US_VIX", "美國 VIX", "U.S. VIX", "", 1, "20 以下算平靜", "Below 20 is calm"),
    ("TW_MARGIN_MAINTENANCE", "台股融資維持率", "Taiwan margin maintenance", "%", 1, "低於 130% 追繳", "Margin calls start below 130%"),
    ("TW_MARGIN_BALANCE", "台股融資餘額", "Taiwan margin loans", " 億", 0, "借錢買股票的總額", "Money borrowed to buy shares"),
    ("BAMLH0A0HYM2", "美國高收益債利差", "U.S. high-yield spread", "%", 2, "變大代表怕公司還不出錢", "Wider means more fear of default"),
    ("DFII10", "美國十年實質利率", "U.S. 10-year real yield", "%", 2, "越高，股票的評價越受壓", "Higher weighs on share valuations"),
)


def thermometer(data, now):
    table, last = [], ""
    for code, zh, en, unit, digits, why, why_en in THERMOMETER:
        points = points_of(data, code)
        before = back(points, 30) if points else None
        if before is None:
            continue
        last, value = max(last, points[-1][0]), points[-1][1]
        show = lambda number: t(f"{number:,.{digits}f}{unit}", f"NT${number / 10:,.1f}B" if unit == " 億" else None)
        table.append([t(zh, en), show(value), show(before), t(why, why_en)])
    if len(table) < 4:
        return None
    return card("thermometer", last, last, t("市場現在有多緊張", "How nervous is the market?"),
                t("六個數字，和一個月前比。", "Six numbers, next to where they were a month ago."),
                [column("指標", "Measure"), column("現在", "Now", number=True), column("一個月前", "A month ago", number=True), column("怎麼看", "How to read it", wide=True)], table,
                t("各指標公布的時間不同，現在這一欄是各自最新的一筆。", "The measures are published at different times; “now” is the newest of each."),
                t("期交所（台灣恐慌指數為依其資料估算）、證交所、Cboe、FRED", "TAIFEX (Taiwan VIX estimated from its data), TWSE, Cboe and FRED"), "市場現在有多緊張？六個數字，和一個月前比：",
                [f"{row[0]['zh']}：{row[2]['zh']} → {row[1]['zh']}" for row in table], "每個數字怎麼看，寫在表裡：")


STANCES = {"逆風": t("逆風", "Headwind", "down"), "順風": t("順風", "Tailwind", "up"), "中性": t("中性", "Neutral")}


def short_reason(text, limit=30) -> str:
    """The first clauses of a reading, without what stands in brackets: enough for a table, the rest is on the macro page."""
    kept = ""
    for clause in re.split(r"(?<=[，、])", re.sub(r"（[^（）]*）", "", text)):
        if kept and len(kept) + len(clause) > limit:
            break
        kept += clause
    return kept.strip("，、 ")


def macro_winds(data, now):
    found = []
    for row in data["macro_nodes"]:
        match = re.match(r"【判讀】\s*(逆風|順風|中性)\s*([^；。\n]*)", row["content"])
        if match and row["code"] in NODES_EN:
            found.append((list(STANCES).index(match[1]), row["code"], match[1], short_reason(match[2]), row["updatedAt"][:10]))
    if len(found) < 3:
        return None
    found.sort()
    last, count = max(item[4] for item in found), lambda view: sum(item[2] == view for item in found)
    table = [[t(NODES[code], NODES_EN[code]), STANCES[view], t(why or "—", "—"), t(day[5:].replace("-", "/"))] for _, code, view, why, day in found]
    names = lambda view: "、".join(row[0]["zh"] for row in table if row[1]["zh"] == view) or "沒有"
    return card("macro-winds", last, last, t("這週總經的順風和逆風", "Tailwinds and headwinds in the economy"),
                t(f"{len(found)} 個總經項目：{count('逆風')} 個逆風、{count('順風')} 個順風、{count('中性')} 個中性。",
                  f"{len(found)} readings of the economy: {count('逆風')} headwinds, {count('順風')} tailwinds, {count('中性')} neutral."),
                [column("項目", "Item"), column("對股市", "For shares"), column("最新數字", "Latest numbers", wide=True, zh_only=True), column("更新", "Updated", number=True)], table,
                t("由 AI 依公布的數字判讀，每一項都能在總體經濟頁看到原始數字與推論。", "Read by AI from published numbers. The macro page shows the numbers and the reasoning behind each item."),
                t("FRED、BLS、中央銀行、財政部等官方統計", "FRED, BLS, Taiwan's central bank and customs statistics"),
                f"現在的總體經濟，對股市是順風還是逆風？{len(found)} 個項目一個一個看。", [f"逆風：{names('逆風')}", f"順風：{names('順風')}", f"中性：{count('中性')} 個"], "每一項的數字都在表裡：")


BANKS = (("美國", "United States", ("DFEDTARL", "DFEDTARU")), ("歐元區", "Euro area", ("ECBDFR",)), ("台灣", "Taiwan", ("POLICY_RATE_TW",)),
         ("日本", "Japan", ("POLICY_RATE_JP",)), ("韓國", "Korea", ("POLICY_RATE_KR",)))


def policy_rates(data, now):
    table, changes = [], []
    for zh, en, codes in BANKS:
        parts = [points_of(data, code) for code in codes]
        if not all(parts):
            continue
        show = lambda values: t("–".join(f"{value:.2f}" for value in values) + "%")
        old = [back(points, 365) for points in parts]
        points = parts[-1]
        moved = next((index for index in range(len(points) - 1, 0, -1) if points[index][1] != points[index - 1][1]), None)
        if moved:
            changes.append(points[moved][0])
            change = points[moved][1] - points[moved - 1][1]
            size = f"{abs(change):.3f}".removesuffix("0")
            word = (f"升 {size}", f"up {size}") if change > 0 else (f"降 {size}", f"down {size}")
            step = t(f"{points[moved][0]} {word[0]}", f"{points[moved][0]} {word[1]}", "up" if change > 0 else "down")
        else:
            step = t("一年多沒變", "No change for over a year")
        table.append([t(zh, en), show([points[-1][1] for points in parts]), show(old) if None not in old else t("—"), step])
    if len(table) < 4 or not changes:
        return None
    last = max(changes)
    return card("policy-rates", last, max(points_of(data, codes[-1])[-1][0] for *_, codes in BANKS if points_of(data, codes[-1])), t("五個央行現在的利率", "Five central banks, one table"),
                t("利率高的地方比較吸引錢，差距變大時匯率就會動。", "Money moves to where rates are higher; when the gaps change, currencies move."),
                [column("央行", "Central bank"), column("現在", "Now", number=True), column("一年前", "A year ago", number=True), column("最近一次調整", "Last change", number=True)], table,
                t("美國是目標區間，歐元區是存款利率，台灣是重貼現率。", "The U.S. figure is a target range, the euro area's the deposit rate, Taiwan's the rediscount rate."),
                t("FRED、國際清算銀行、中央銀行", "FRED, BIS and Taiwan's central bank"), "五個央行現在的利率，放在一起看：",
                [f"{row[0]['zh']}：{row[1]['zh']}（{row[3]['zh']}）" for row in table], "一年前是多少，也在表裡：")


def yearly(points) -> dict[str, float]:
    values = dict(points)
    before = lambda period: f"{int(period[:4]) - 1}{period[4:]}"
    return {period: (value / values[before(period)] - 1) * 100 for period, value in points if values.get(before(period))}


def us_economy(data, now):
    prices, core = yearly(points_of(data, "CUUR0000SA0")), yearly(points_of(data, "CUUR0000SA0L1E"))
    jobless, jobs = dict(points_of(data, "LNS14000000")), points_of(data, "CES0000000001")
    added = {period: value - jobs[index][1] for index, (period, value) in enumerate(jobs[1:])}
    if len(prices) < 3 or len(core) < 3:
        return None
    newest = max(set(prices) & set(core))   # the jobs report comes out first; the month is complete when prices are out too
    recent = [period for period in sorted({*prices, *jobless}, reverse=True) if period <= newest][:6]
    show = lambda values, period, form: t(form(values[period])) if period in values else t("—")
    hires = lambda period: t(f"{added[period] / 10:+,.1f} 萬人", f"{added[period] * 1000:+,.0f}") if period in added else t("—")
    table = [[t(period), show(prices, period, "{:.1f}%".format), show(core, period, "{:.1f}%".format), show(jobless, period, "{:.1f}%".format), hires(period)] for period in recent]
    top = table[0]
    return card("us-economy", recent[0], now.astimezone(TAIPEI).date().isoformat(), t("美國物價與就業，近六個月", "U.S. prices and jobs, last six months"),
                t("聯準會看的就是這兩件事：物價降不降，就業穩不穩。", "The two things the Fed watches: whether prices cool and whether jobs hold."),
                [column("月份", "Month"), *[column(zh, en, number=True) for zh, en in (("物價年增", "Prices, y/y"), ("核心物價年增", "Core, y/y"), ("失業率", "Unemployment"), ("新增就業", "Jobs added"))]], table,
                t("核心物價不含食品和能源。新增就業之後還會修正。「—」是官方沒有公布那個月。", "Core leaves out food and energy. Job numbers are revised later. A dash means the month was never published."),
                t("美國勞工統計局 (BLS)", "U.S. Bureau of Labor Statistics"), f"美國 {int(recent[0][5:])} 月物價年增 {top[1]['zh']}，扣掉食品和能源是 {top[2]['zh']}，失業率 {top[3]['zh']}。",
                [f"{row[0]['zh']}：物價 {row[1]['zh']}、失業率 {row[3]['zh']}" for row in table if row[1]["zh"] != "—"], "聯準會看的就是這兩件事。整張表：", until(recent[0]))


def exports(data, now):
    taiwan, korea = yearly(points_of(data, "TW_EXPORTS")), yearly(points_of(data, "XTEXVA01KRM667S"))
    recent = sorted({*taiwan} & {*korea}, reverse=True)[:6]   # a month missing here may be out already: never call it unpublished
    if len(recent) < 3:
        return None
    table = [[t(period), signed(taiwan[period]), signed(korea[period])] for period in recent]
    lines = [f"{row[0]['zh']}：台灣 {row[1]['zh']}、韓國 {row[2]['zh']}" for row in table]
    return card("exports", recent[0], now.astimezone(TAIPEI).date().isoformat(), t("台灣和韓國的出口還在成長嗎", "Are Taiwan's and Korea's exports still growing?"),
                t("這兩國賣的是晶片和伺服器，出口往往比全球景氣早轉彎。", "Both sell chips and servers, so their exports tend to turn before the world economy does."),
                [column("月份", "Month"), column("台灣出口年增", "Taiwan, y/y", number=True), column("韓國出口年增", "Korea, y/y", number=True)], table,
                t("台灣用新台幣計算，韓國用美元計算，看方向，不要直接比大小。", "Taiwan is in Taiwan dollars and Korea in U.S. dollars: compare the direction, not the size."),
                t("財政部關務署、OECD（FRED）", "Taiwan customs and OECD via FRED"), "想知道全球景氣，先看台灣和韓國的出口：", lines, "這兩國賣的是晶片和伺服器，常常先轉彎。整張表：", until(recent[0]))


# ---- industries and companies (Uiobbeci) ----

QUARTER = lambda period: f"{period[:4]} Q{(int(period[5:7]) + 2) // 3}"


def cloud_capex(data, now):
    spent, earned, share = (dict(points_of(data, code)) for code in ("CSP_CAPEX", "CSP_OPERATING_CASH_FLOW", "CSP_CAPEX_OCF_RATIO"))
    recent = [period for period in sorted(spent, reverse=True) if period in earned and period in share][:6]
    if len(recent) < 3:
        return None
    dollars = lambda value: t(f"{value * 10:,.0f} 億美元", f"US${value:,.0f}B")
    table = [[t(QUARTER(period)), dollars(spent[period]), dollars(earned[period]), t(f"{share[period]:.0f}%", tone="up" if share[period] > 100 else None)] for period in recent]
    return card("cloud-capex", recent[0], now.astimezone(TAIPEI).date().isoformat(), t("五大雲端一季花多少錢蓋機房", "What five cloud companies spend on data centres"),
                t(f"{QUARTER(recent[0])} 花了 {table[0][1]['zh']}，是本業賺進現金的 {table[0][3]['zh']}。", f"{QUARTER(recent[0])}: {table[0][1]['en']}, or {table[0][3]['en']} of the cash their business brought in."),
                [column("季度", "Quarter"), column("資本支出", "Capital spending", number=True), column("本業現金流入", "Operating cash", number=True), column("占本業現金", "Share of cash", number=True)], table,
                t("微軟、Alphabet、亞馬遜、Meta、甲骨文合計。超過 100% 代表當季賺的現金不夠花，要動用存款或借錢。",
                  "Microsoft, Alphabet, Amazon, Meta and Oracle together. Above 100% the quarter's cash did not cover it, so savings or loans did."),
                t("五家公司的 SEC 季報", "The companies' SEC filings"), f"五大雲端一季花 {table[0][1]['zh']}蓋機房，是本業賺進現金的 {table[0][3]['zh']}。",
                [f"{row[0]['zh']}：{row[1]['zh']}（{row[3]['zh']}）" for row in table], "超過 100% 代表當季賺的不夠花。整張表：", until(QUARTER(recent[0])))


FINANCING = (("NVDA_GUARANTEE_EXPOSURE", "NVIDIA 替客戶擔保上限", "NVIDIA's guarantees for customers"), ("NVDA_NON_MARKETABLE_EQUITY", "NVIDIA 投資未上市公司", "NVIDIA's stakes in private companies"),
             ("CRWV_DEBT", "CoreWeave 的負債", "CoreWeave's debt"), ("CRWV_DEBT_DUE_12M", "CoreWeave 一年內要還", "CoreWeave's debt due within a year"),
             ("CRWV_CASH", "CoreWeave 手上現金", "CoreWeave's cash"), ("CRWV_RPO", "CoreWeave 已簽約未認列", "CoreWeave's signed backlog"))


def ai_financing(data, now):
    """Each figure carries its own month: a company does not report every figure every quarter, so "the time before" can be long ago."""
    table, last = [], ""
    def month(code, period):
        """The series are stored by calendar quarter; NVIDIA's quarters end two months earlier (January, April, July, October)."""
        return f"{period[:4]}-{int(period[5:7]) - 2:02d}" if code.startswith("NVDA") else period
    for code, zh, en in FINANCING:
        points = points_of(data, code)
        if len(points) > 1:
            (before, old), (period, new) = points[-2:]
            last = max(last, month(code, period))
            figure = lambda value, when: t(f"{value * 10:,.{0 if value >= 1 else 1}f} 億（{month(code, when)}）", f"{value:,.1f}B ({month(code, when)})")
            table.append([t(zh, en), figure(new, period), figure(old, before)])
    if len(table) < 3:
        return None
    return card("ai-financing", last, now.astimezone(TAIPEI).date().isoformat(), t("AI 機房的錢是誰借的", "Who is borrowing for AI data centres?"),
                t("晶片公司替客戶擔保，客戶借錢買晶片。", "The chip maker backs its customers, and the customers borrow to buy chips. Six numbers show how far that chain is stretched."),
                [column("項目", "Item"), column("最新（美元）", "Latest (US$)", number=True), column("上一次公布", "Reported before", number=True)], table,
                t("括號是季底的月份，每一項公布的時間不同。擔保上限是最壞情況要負擔的金額，不是已經付出的錢。",
                  "The month in brackets is the end of the quarter; the figures are not all reported each time. A guarantee limit is the worst case, not money already paid."),
                t("NVIDIA、CoreWeave 的 SEC 季報", "NVIDIA and CoreWeave SEC filings"), "AI 機房的錢是誰借的？晶片公司替客戶擔保，客戶借錢買晶片。",
                [f"{row[0]['zh']}：{row[1]['zh']}" for row in table], "單位是美元，上一次公布多少也在表裡：", until(last))


def revenue(data, now):
    rows = [row for row in data["revenues"] if row.get("yoyPercent") is not None]
    if not rows:
        return None
    last = max(row["period"] for row in rows)
    found = sorted((row for row in rows if row["period"] == last), key=lambda row: -row["yoyPercent"])
    if len(found) < 10 or len(found) < .8 * len(rows):
        return None   # companies report until the tenth of the month
    table = [[stock(row["name"], row["code"]), signed(row["yoyPercent"]), t(f"{row['revenue'] / 1e5:,.1f} 億", f"NT${row['revenue'] / 1e6:,.2f}B")] for row in found[:15]]
    return card("revenue", last, now.astimezone(TAIPEI).date().isoformat(), t(f"{int(last[5:])} 月營收，誰成長最多", "Whose monthly revenue grew most?"),
                t(f"本站追蹤的 {len(found)} 家台灣公司，依年增率排名。", f"{len(found)} Taiwan companies this site follows, by growth from a year earlier. Month: {last}."),
                [column("公司", "Company"), column("比去年同月", "vs a year ago", number=True), column("單月營收", "Revenue", number=True)], table,
                t("年增率高，也可能是去年同月特別低。營收成長不等於獲利成長。", "Growth can be high because last year was low, and more revenue is not always more profit."),
                t("公開資訊觀測站月營收", "Taiwan's Market Observation Post System"), f"{int(last[5:])} 月營收出來了。{len(found)} 家公司裡，年增最多的是：",
                [f"{row[0]['zh']}：{row[1]['zh']}" for row in table], "年增高，也可能是去年太低。完整排名：", until(last))


def conference(data, now):
    """The newest investor conference whose slides were read: one card per company and date."""
    today = now.astimezone(TAIPEI).date()
    held = [row for row in data["conferences"] if row.get("keyPoints") and timedelta(0) <= today - row["heldOn"] <= timedelta(days=45)]
    for row in sorted(held, key=lambda item: item["heldOn"], reverse=True):
        lines = [line.strip("・ 　").strip() for line in row["keyPoints"].split("\n") if line.strip("・ 　").strip()]
        if len(lines) >= 3:
            day = row["heldOn"].isoformat()
            return card("conference", f"{row['code']}-{day}", day, t(f"{row['name']}法說會說了什麼", f"What {row['code']} told investors"),
                        t(f"{row['name']}（{row['code']}）{day} 法說會的重點。", f"Key points of the investor conference of {row['code']} on {day}, in Chinese."),
                        [column("重點", "Key points (in Chinese)", wide=True)], [[t(line)] for line in lines[:8]],
                        t("由 AI 整理公司公開的簡報，說法是公司自己的，細節以原始簡報為準。", "Summarised by AI from the company's own slides. The claims are the company's; the slides are what counts."),
                        t("公開資訊觀測站法說會簡報", "Investor conference slides, Market Observation Post System"), f"{row['name']}法說會說了什麼？", lines, "其他重點：")
    return None


def insiders(data, now):
    """Months in which everybody rose by the same share (a stock dividend) say nothing about conviction."""
    rows = [row for row in data["insiders"] if row["net"] > 0 and not row.get("uniform")]
    if len(rows) < 3:
        return None
    last = max(row["month"] for row in rows)
    found = sorted((row for row in rows if row["month"] == last), key=lambda row: (-row["increased"], -row["net"]))[:15]
    if len(found) < 3:
        return None
    table = [[stock(row["name"], row["code"]), t(f"{row['increased']} 人", row["increased"]), t(f"{row['net'] / 1000:,.0f} 張", f"{row['net']:,} shares")] for row in found]
    return card("insiders", last, now.astimezone(TAIPEI).date().isoformat(), t("哪些公司的董監事在加碼", "Where directors added shares"),
                t(f"{last} 和上個月比，董監事與經理人持股增加的公司。", f"Companies whose directors and managers held more shares in {last} than the month before."),
                [column("公司", "Company"), column("幾個人增加", "People", number=True), column("合計增加", "Added", number=True)], table,
                t("可能包含員工認股、配股，不一定是從市場買的。", "This can include employee plans and share grants, not only purchases in the market."),
                t("公開資訊觀測站董監持股", "Insider holdings, Market Observation Post System"), "公司的董監事自己有沒有在加碼？這個月增加的有：",
                [f"{row[0]['zh']}：{row[1]['zh']}，合計 {row[2]['zh']}" for row in table], "可能包含員工認股，不一定是從市場買的。完整名單：", until(last))


def market_sizes(data, now):
    rows = [row for row in data["market_sizes"] if row.get("latest") and row["latest"].get("forecastValue")]
    if len(rows) < 3:
        return None
    def money(value, item):
        scale = {"million": .01, "billion": 10, "trillion": 10000}.get(item["unit"], 10)
        return t(f"{value * scale:,.0f} 億{'美元' if item['currency'] == 'USD' else item['currency']}", f"{'US$' if item['currency'] == 'USD' else item['currency'] + ' '}{value:g} {item['unit']}")
    today = now.astimezone(TAIPEI).date()
    table = [[t(row["name"]["zh"], row["name"]["en"]), t(f"{money(item['value'], item)['zh']}（{item['year']}）", f"{money(item['value'], item)['en']} ({item['year']})"),
              t(f"{money(item['forecastValue'], item)['zh']}（{item['forecastYear']}）", f"{money(item['forecastValue'], item)['en']} ({item['forecastYear']})")]
             for row in rows for item in [row["latest"]]]
    return card("market-sizes", f"{today.year}-Q{(today.month + 2) // 3}", today.isoformat(), t("這些題材的市場到底有多大", "How big are these markets really?"),
                t("題材多熱是一回事，市場多大是另一回事。", "How hot a theme is and how big its market is are two different things. Every figure has a source."),
                [column("市場", "Market"), column("現在", "Now", number=True), column("預估", "Forecast", number=True)], table,
                t("由不同研究機構估計，算法不同，不適合直接互相比較。預估不等於會發生。", "Estimates come from different research firms with different methods. A forecast is not a fact."),
                t("、".join(dict.fromkeys(re.split("[（《]", row["latest"]["sourceName"])[0].strip() for row in rows)), "Research firms named on the stock pages"),
                "題材很熱，但市場到底有多大？", [f"{row[0]['zh']}：{row[1]['zh']} → {row[2]['zh']}" for row in table], "每一筆的出處都在站上：", compiled(today.isoformat()))


def sector_pairs(data, now):
    rows = data["sectors"]
    if len(rows) < 3:
        return None
    today = now.astimezone(TAIPEI).date()
    table = [[t(row["name"], SECTORS_EN.get(row["id"], row["id"])), t("、".join(item["name"] for item in row["us"][:4]), ", ".join(item["name"] for item in row["us"][:4])),
              t("、".join(item["name"] for item in row["tw"][:4]), ", ".join(item["code"] for item in row["tw"][:4]))] for row in rows]
    return card("sector-pairs", f"{today.year}-Q{(today.month + 2) // 3}", today.isoformat(), t("美股動了，台股看誰", "When U.S. shares move, which Taiwan shares follow?"),
                t("同一條供應鏈，美國和台灣各有哪些公司。", "The U.S. and Taiwan names of the same supply chains."),
                [column("產業", "Sector"), column("美股", "U.S.", wide=True), column("台股", "Taiwan", wide=True)], table,
                t("同一個產業不代表會一起漲跌，客戶、產品和比重都不同。", "The same sector does not mean the same move: customers, products and weights differ."),
                t("本站的跨市場類股清單", "This site's cross-market sector list"), "美股一動，台股跟著看誰？同一條供應鏈，兩邊各有這些公司：",
                [f"{row[0]['zh']}：{row[1]['zh'].split('、')[0]} ↔ {'、'.join(row[2]['zh'].split('、')[:2])}" for row in table], "完整對照表：", compiled(today.isoformat()))


def report_topics(data, now):
    """How many statements of the last seven days of public reports lean which way. Counts only: the reports' own words stay on their pages."""
    since = (now - timedelta(days=7)).date().isoformat()
    counts, reports, last = {}, set(), ""
    for claim in data["claims"]:
        day = (claim.get("published_at") or "")[:10]
        if day >= since and claim.get("segment") in SEGMENTS and claim.get("direction") in ("tailwind", "headwind", "neutral"):
            counts.setdefault(claim["segment"], {"tailwind": 0, "neutral": 0, "headwind": 0})[claim["direction"]] += 1
            reports.add(claim["report_id"])
            last = max(last, day)
    if len(counts) < 3 or len(reports) < 5 or sum(sum(found.values()) for found in counts.values()) < 12:
        return None
    ranked = sorted(counts.items(), key=lambda item: (-sum(item[1].values()), item[0]))
    table = [[t(*SEGMENTS[segment]), *[t(found[side]) for side in ("tailwind", "neutral", "headwind")]] for segment, found in ranked]
    return card("report-topics", last, last, t("這週的研究報告在看好什麼", "What this week's research reports favour"),
                t(f"{len(reports)} 份公開報告，每個主張分成順風、中性、逆風來數。", f"{len(reports)} public reports, with every statement counted as a tailwind, neutral or a headwind."),
                [column("產業", "Industry"), *[column(zh, en, number=True) for zh, en in (("順風", "Tailwind"), ("中性", "Neutral"), ("逆風", "Headwind"))]], table,
                t("由 AI 分類，數量多只代表談的人多，不代表說得對。", "Sorted by AI. A higher count means more was said, not that it is right."),
                t("本站研究報告頁的公開報告", "The public reports on this site"), f"這週 {len(reports)} 份研究報告，最多人談的是{table[0][0]['zh']}。",
                [f"{row[0]['zh']}：順風 {row[1]['zh']}、逆風 {row[3]['zh']}" for row in table], "談的人多，不代表說得對。整張表：")


@dataclass(frozen=True)
class Kind:
    id: str
    build: Callable
    researcher: str
    more: str                              # the page of the site with the live numbers
    weekday: int | None = None             # the day it is posted (0 = Monday); None: Tuesdays and Thursdays, or when a day has nothing of its own
    fresh_days: int = 45                   # how long after it was made it may still be posted
    zone: ZoneInfo = TAIPEI                # whose trading day its data belongs to
    revision: int = 1                      # raise it when the rule was wrong: older issues disappear and are made again


KINDS = (
    Kind("volume-week", volume_week, "maya", "/stocks/", weekday=5, fresh_days=3),
    Kind("strong-tw", strong_tw, "maya", "/stocks/", weekday=6, fresh_days=3),
    Kind("strong-us", strong_us, "maya", "/stocks/", weekday=6, fresh_days=3, zone=NEW_YORK),
    Kind("institutional-week", institutional_week, "maya", "/stocks/", weekday=4, fresh_days=2),
    Kind("market-levels", market_levels, "maya", "/tools/trend", weekday=2, fresh_days=2),
    Kind("trend-six", trend_six, "maya", "/tools/trend", weekday=2, fresh_days=2),
    Kind("macro-winds", macro_winds, "chin", "/macro/", weekday=0, fresh_days=6),
    Kind("thermometer", thermometer, "chin", "/tools/fear", fresh_days=2),
    Kind("policy-rates", policy_rates, "chin", "/macro/"),
    Kind("us-economy", us_economy, "chin", "/macro/"),
    Kind("exports", exports, "chin", "/macro/", revision=2),   # 1 called months unpublished that only this server could not read
    Kind("cloud-capex", cloud_capex, "uiobbeci", "/macro/"),
    Kind("ai-financing", ai_financing, "uiobbeci", "/macro/"),
    Kind("revenue", revenue, "uiobbeci", "/stocks/", fresh_days=20),
    Kind("conference", conference, "uiobbeci", "/stocks/"),
    Kind("insiders", insiders, "uiobbeci", "/stocks/", fresh_days=30),
    Kind("market-sizes", market_sizes, "uiobbeci", "/stocks/"),
    Kind("sector-pairs", sector_pairs, "uiobbeci", "/stocks/"),
    Kind("report-topics", report_topics, "uiobbeci", "/reports/", fresh_days=6),
)
BY_ID = {kind.id: kind for kind in KINDS}

"""2026-12-23: strong Taiwan stocks, market-wide (docs/TW_WATCH.md).

Owner: US strong movers reach Telegram but Taiwan ones do not; any Taiwan stock up about 4-5% or more should, holding or not,
and then follow the same short-term rules.
"""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.services import intraday_alerts as ia
from maya_sawa.services import tw_watch as tw

TPE = ZoneInfo("Asia/Taipei")
WED = datetime(2026, 12, 23, 10, 0, tzinfo=TPE)


def mover(code, pct, turnover=2e9, name=None, price=100.0):
    return {"symbol": code, "name": name or f"公司{code}", "pct": pct, "price": price, "turnover": turnover}


def database():
    from maya_sawa.databases.us_watch_db import TwWatch, UsWatchDatabase
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    return UsWatchDatabase(engine, TwWatch)


def quote(code, pct, now=WED, close=100.0):
    return {"symbol": code, "name": f"公司{code}", "productType": "stock", "close": close, "changePercent": pct,
            "volumeShares": 10_000_000, "timestamp": now.isoformat()}


# ---- parser ----

def test_the_yahoo_turnover_ranking_is_read_from_the_page():
    page = ('<script>x={"undefined":{"data":{"isFetching":false,"list":[{"change":"9","changePercent":"+9.93%","name":"中華資安","price":"1,234.5",'
            '"symbol":"7765.TW","turnoverK":"9928610","volume":"1"},{"change":"-57","changePercent":"-9.91%","name":"穩懋","price":"518",'
            '"symbol":"3105.TWO","turnoverK":"21918660"},{"change":"0","changePercent":"-","name":"停牌","price":"-","symbol":"9999.TW","turnoverK":"-"}],'
            '"rankTime":"2026-12-23T14:35:57+08:00"}}}</script>')
    day, rows = tw.parse_ranking(page)
    assert day == "2026-12-23"
    assert rows == [{"symbol": "7765", "name": "中華資安", "pct": 9.93, "price": 1234.5, "turnover": 9928610000.0},
                    {"symbol": "3105", "name": "穩懋", "pct": -9.91, "price": 518.0, "turnover": 21918660000.0}]
    assert tw.parse_ranking("<html>changed</html>") == (None, [])


# ---- the rules ----

def test_any_company_up_5_percent_on_real_turnover_is_new_once_a_day():
    rows, fresh = tw.update([], [mover("6550", 6.2), mover("2454", 4.9), mover("5203", 9.9, 4e8), mover("00631L", 7.0), mover("0050", 5.5)], set(), WED)
    assert [m["symbol"] for m in fresh] == ["6550"]  # 4.9% is below the line, 5203 is too thin, funds are not companies
    rows, fresh = tw.update(rows, [mover("6550", 8.0)], set(), WED + timedelta(minutes=15))
    assert fresh == []


def test_stocks_already_in_the_personal_alerts_are_left_to_them():
    rows, fresh = tw.update([], [mover("3081", 6.0)], {"3081"}, WED)
    assert rows == [] and fresh == []


def test_a_followed_stock_is_not_announced_again_the_next_day_and_leaves_after_ten_days():
    rows, _ = tw.update([], [mover("6550", 6.2)], set(), WED)
    rows, fresh = tw.update(rows, [mover("6550", 5.5)], set(), WED + timedelta(days=1))
    assert fresh == [] and [r["symbol"] for r in rows] == ["6550"]  # its own 5% alert covers the day
    rows, _ = tw.update(rows, [], set(), WED + timedelta(days=12))
    assert rows == []


def test_only_the_25_most_traded_are_followed_and_the_rest_are_still_announced_once():
    movers = [mover(str(1101 + i), 6.0, 1e9 + i * 1e8) for i in range(40)]
    rows, fresh = tw.update([], movers, set(), WED)
    assert len(fresh) == 40 and len(tw.followed(rows)) == tw.MAX_FOLLOWED == 25
    assert "1140" in {r["symbol"] for r in tw.followed(rows)} and "1101" not in {r["symbol"] for r in tw.followed(rows)}
    rows, fresh = tw.update(rows, movers, set(), WED + timedelta(minutes=15))
    assert fresh == []
    rows, _ = tw.update(rows, [], set(), WED + timedelta(days=1))
    assert len(rows) == 25


def test_one_message_lists_the_most_traded_first_and_fits_telegram():
    title, body = tw.message([mover("6550", 6.2, 1.2e9, "北極星藥業-KY", 50.5), mover("7765", 9.93, 9.93e9, "中華資安", 1234)])
    assert title == "台股漲多：2 檔漲超過 5%"
    assert body.index("7765 中華資安 +9.9%") < body.index("6550 北極星藥業-KY +6.2%")
    assert "成交 99 億" in body and "3 個百分點" in body
    assert tw.message([mover("7765", 9.93)])[0] == "台股漲多：7765 公司7765 +9.9%"
    _, long = tw.message([mover(str(1101 + i), 6.0, 1e9 + i, "名字很長的公司") for i in range(120)])
    assert len(long) < 3500 and "另有" in long


# ---- the monitor ----

class Alerts:
    def __init__(self):
        self.marked, self.checked = [], []

    async def mark_alerted(self, symbol, pct, now):
        self.marked.append((symbol, pct))

    async def check(self, quotes, now=None):
        self.checked.append(quotes)


def test_the_scan_confirms_with_exchange_prices_announces_once_and_follows():
    sent, asked, alerts, db = [], [], Alerts(), database()

    def quotes(items):
        asked.append([i["code"] for i in items])
        return [quote("6550", 6.4), quote("2349", 3.0), {**quote("TAIEX", 6.0), "productType": "index"}]
    # The ranking may lag: 6550 shows 4.5% there and is really at 6.4%; 2349 shows 6% and has fallen back to 3%.
    monitor = tw.TwWatchMonitor(db=db, send=lambda *a: sent.append(a) or {"sent": True}, quotes=quotes, alerts=alerts,
                                ranking=lambda day: [mover("6550", 4.5), mover("2349", 6.0), mover("1101", 1.0)])
    asyncio.run(monitor.refresh(set(), WED))
    asyncio.run(monitor.refresh(set(), WED + timedelta(minutes=1)))   # too soon for both the scan and the follow-up
    asyncio.run(monitor.refresh(set(), WED + timedelta(minutes=16)))  # nothing new
    assert len(sent) == 1 and "6550" in sent[0][1] and sent[0][0] == "move_quiet"
    assert asked[0] == ["6550", "2349"] and alerts.marked == [("6550", 6.4)]
    assert [q["symbol"] for q in alerts.checked[-1]] == ["6550"]
    assert "台股漲多" in alerts.checked[-1][0]["context"] and alerts.checked[-1][0]["priceOnly"] is True


def test_exchange_prices_down_falls_back_to_the_ranking_and_a_failed_message_is_tried_again():
    sent, results, db = [], [{"sent": False}, {"sent": True}], database()
    monitor = tw.TwWatchMonitor(db=db, send=lambda *a: sent.append(a) or results.pop(0), quotes=lambda items: [], alerts=Alerts(),
                                ranking=lambda day: [mover("6550", 6.0)])
    asyncio.run(monitor.refresh(set(), WED))
    assert db.load() == []
    asyncio.run(monitor.refresh(set(), WED + timedelta(minutes=16)))
    assert len(sent) == 2 and [r["symbol"] for r in db.load()] == ["6550"]


def test_yesterdays_ranking_on_a_holiday_is_ignored():
    pages = lambda client, kind, exchange: ("2026-12-22", [mover("6550", 6.0)])
    assert tw.fetch_ranking(WED.date(), read=pages) == []
    assert [r["symbol"] for r in tw.fetch_ranking(datetime(2026, 12, 22).date(), read=pages)] == ["6550"]


def test_both_the_most_traded_and_the_biggest_gainers_are_read_and_one_failing_page_does_not_stop_the_rest():
    # 2026-12-23: the 100th most traded listed stock had NT$1.27 billion, so gainers between 0.5 and 1.27 billion were missed.
    def pages(client, kind, exchange):
        if (kind, exchange) == ("turnover", "TWO"):
            raise RuntimeError("down")
        return "2026-12-23", [mover({"turnover": "2330", "change-up": "5203"}[kind], 6.0), mover("6550" if exchange == "TAI" else "6446", 7.0)]
    assert {r["symbol"] for r in tw.fetch_ranking(WED.date(), read=pages)} == {"2330", "5203", "6550", "6446"}


def test_it_scans_only_while_taipei_trades():
    assert tw.in_scan_hours(WED) and tw.in_scan_hours(WED.replace(hour=13, minute=39))
    assert not tw.in_scan_hours(WED.replace(hour=8, minute=59)) and not tw.in_scan_hours(WED.replace(hour=13, minute=41))
    assert not tw.in_scan_hours(WED + timedelta(days=3))


# ---- the shared short-term rules ----

def test_after_the_announcement_only_another_3_points_or_a_5_point_pullback_alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(ia, "notify", lambda alerts: sent.extend(alerts) or len(alerts))
    monitor = ia.IntradayAlertMonitor(history_taiwan=lambda c, d: [], volume_history_taiwan=lambda c, d: [], state_store=None)

    async def run():
        await monitor.mark_alerted("6550", 6.4, WED)
        for pct in (6.4, 7.0, 9.4, 4.4):
            await monitor.check([{**quote("6550", pct), "context": "台股漲多"}], WED)
    asyncio.run(run())
    assert [(a["kind"], a["pct"]) for a in sent] == [("rise", 9.4), ("pullback", 4.4)]


def test_a_price_only_quote_never_sends_the_volume_alert_but_keeps_its_note():
    days = [[(WED.date() - timedelta(days=i)).isoformat(), 1000] for i in range(1, 300)]
    base = {**quote("6550", 6.0), "volumeHistory": days}
    assert "volume" in {a["kind"] for a in ia.evaluate({}, base, WED)[1]}
    alerts = ia.evaluate({}, {**base, "priceOnly": True}, WED)[1]
    assert [a["kind"] for a in alerts] == ["rise"] and "成交量" in alerts[0]["body"]


def test_the_list_is_public(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from maya_sawa.api import market
    from maya_sawa.databases import us_watch_db as module
    db = database()
    rows, _ = tw.update([], [mover("6550", 6.2)], set(), WED)
    db.save(rows)
    monkeypatch.setattr(module, "tw_watch_db", db)
    app = FastAPI()
    app.include_router(market.router)
    body = TestClient(app).get("/market/tw-watch").json()
    assert body["watching"][0]["symbol"] == "6550" and body["watching"][0]["expiresAt"] and body["rules"]["strongPct"] == 5.0

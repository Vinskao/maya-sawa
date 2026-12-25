"""「登入才能看創辦人前三大以外的標的物以及報酬率」(2026-12-25). docs/PUBLIC_API.md"""
import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api import market, tw_benchmark
from maya_sawa.core.auth import keycloak
from maya_sawa.services.holdings_visibility import (largest, visitor_brief, visitor_dashboard, visitor_events, visitor_message,
                                                    visitor_monitor, writer_numbers)

# Made-up companies: this repository is public. Largest first, as stored; the future on 1111 and the stock are one holding.
POSITIONS = [{"code": "FUT01", "name": "甲公司期貨", "productType": "futures", "market": "TW", "underlyingCode": "1111"},
             {"code": "1111", "name": "甲公司", "productType": "stock", "market": "TW"},
             {"code": "2222", "name": "2222", "productType": "stock", "market": "JP"},
             {"code": "3333", "name": "丙公司", "productType": "stock", "market": "TW"},
             {"code": "4444", "name": "丁公司", "productType": "stock", "market": "TW"},
             {"code": "ABCD", "name": "ABCD", "productType": "stock", "market": "US"},
             {"code": "5555", "name": "戊公司", "productType": "stock", "market": "TW"}]
SECRET = ("4444", "丁公司", "ABCD", "5555", "戊公司")


def board():
    return {"fixed": {"code": "TXF"}, "automatic": {"snapshotAt": "2026-12-25", "positions": POSITIONS}, "custom": [{"code": "6666"}], "customLimit": 5}


def brief():
    instruments = [{"code": p["code"], "name": p["name"], "productType": p["productType"], "market": p["market"], "group": "automatic",
                    "spotCode": p.get("underlyingCode") or (p["code"] if p["market"] == "TW" else None)} for p in POSITIONS]
    instruments.append({"code": "5555", "name": "戊公司", "productType": "stock", "market": "TW", "group": "custom", "spotCode": "5555"})
    stocks = {code: {"code": code, "price": {"close": 1}, "via": [{"code": code, "productType": "stock", "group": "automatic"}]}
              for code in ("1111", "3333", "4444", "5555")}
    stocks["5555"]["via"].append({"code": "5555", "productType": "stock", "group": "custom"})
    overseas = {key: {"code": key[:-3], "market": key[-2:], "group": "automatic"} for key in ("2222-JP", "ABCD-US")}
    return {"instruments": instruments, "stocks": stocks, "overseas": overseas, "collecting": {"history": ["4444", "3333"], "fundamentals": []}}


def events():
    """Holdings, and 7777 that was sold this week. 2222 is a Tokyo stock; the Taiwan stock with the same digits is another company."""
    rows = [("1111", None), ("2222", "JP"), ("2222", None), ("4444", None), ("5555", None), ("7777", None)]
    return {"events": [{"code": code, "name": code, "type": "volume_spike", "highlight": True, **({"market": market} if market else {})}
                       for code, market in rows], "checkedAt": "2026-12-25T18:00:00+08:00"}


def test_a_stock_and_the_future_on_it_are_one_holding():
    assert largest(POSITIONS) == {("TW", "1111"), ("JP", "2222"), ("TW", "3333")}
    assert largest(POSITIONS[:2]) == {("TW", "1111")}


def test_the_visitor_board_has_three_holdings_and_how_many_are_left_out():
    shown = visitor_dashboard(board())
    assert [p["code"] for p in shown["automatic"]["positions"]] == ["FUT01", "1111", "2222", "3333"]
    assert shown["automatic"]["more"] == 3 and shown["custom"] == [{"code": "6666"}]
    assert not any(word in json.dumps(shown, ensure_ascii=False) for word in SECRET)


def test_the_visitor_brief_keeps_a_watched_stock_without_saying_it_is_held():
    shown = visitor_brief(brief())
    assert sorted(shown["stocks"]) == ["1111", "3333", "5555"] and list(shown["overseas"]) == ["2222-JP"]
    assert [v["group"] for v in shown["stocks"]["5555"]["via"]] == ["custom"]
    assert [i["group"] for i in shown["instruments"] if i["code"] == "5555"] == ["custom"]
    assert shown["collecting"]["history"] == ["3333"] and shown["more"] == 3
    assert not any(word in json.dumps(shown, ensure_ascii=False) for word in ("4444", "丁公司", "ABCD"))


def test_the_visitor_monitor_hides_the_mappings_too():
    rows = [{"code": "1111"}, {"code": "2222-JP"}, {"code": "4444"}, {"code": "ABCD-US"}]
    shown = visitor_monitor({"holdings": rows, "nodes": [{"code": "1111", "configuration": {"checks": [], "holdings": rows}}]}, POSITIONS)
    assert [r["code"] for r in shown["holdings"]] == ["1111", "2222-JP"] == [r["code"] for r in shown["nodes"][0]["configuration"]["holdings"]]


def test_the_visitor_event_list_has_the_largest_holdings_and_the_public_lists():
    """The homepage table listed the news of every holding, and of what was sold this week, to anybody (2026-12-25)."""
    shown = visitor_events(events(), POSITIONS, [{"code": "5555", "market": "TW"}])
    assert [(e["code"], e.get("market")) for e in shown["events"]] == [("1111", None), ("2222", "JP"), ("5555", None)]
    assert shown["more"] == 3 and shown["checkedAt"] == events()["checkedAt"]
    assert visitor_events({"events": []}, POSITIONS, [])["more"] == 0


def test_a_visitor_message_leaves_out_what_is_held_and_keeps_the_market():
    """The morning summary has a section with every holding by name; the bell showed it to anybody who was on the site."""
    body = ("📌 持股公告（原文）\n4444 丁公司 12/25 08:00 庫藏股\n\n🏦 外資動向\n外資買超 253 億元，外資持股 41%。\n\n"
            "💼 持股與觀察清單\n丁公司 4444：［利多］訂單\n戊公司 5555：［中性］盤中走強")
    shown = visitor_message({"id": 1, "kind": "update", "title": "台股盤前摘要（2 則）", "body": body})
    assert shown == {"id": 1, "kind": "update", "title": "台股盤前摘要（2 則）", "body": "🏦 外資動向\n外資買超 253 億元，外資持股 41%。"}


def test_only_the_line_about_holdings_goes_when_the_rest_is_about_the_market():
    shown = visitor_message({"title": "盤中", "body": "博通上修展望，ASIC 需求加溫。\n台股對照：關聯持股 4444 丁公司\n下一步看 1/8 營收"})
    assert shown["body"] == "博通上修展望，ASIC 需求加溫。\n下一步看 1/8 營收"
    assert visitor_message({"title": "盤中", "body": "持股 4444 丁公司大跌"}) is None     # nothing else in it
    assert visitor_message({"title": "持股 4444 財報", "body": "營收"}) is None
    assert visitor_message({"title": "美國 CPI", "body": ""}) == {"title": "美國 CPI", "body": ""}


def test_the_writers_figures_do_not_say_what_is_held():
    figures = writer_numbers(brief())
    assert set(figures) == {"1111", "3333", "4444", "5555", "2222-JP", "ABCD-US"}
    assert all("via" not in row and "group" not in row for row in figures.values())


@pytest.fixture
def client(monkeypatch):
    async def dashboard():
        return board()

    async def summary():
        return brief()

    async def news():
        return events()

    async def history(limit):
        return {"returnHistory": [{"date": "2026-12-25", "returnPercent": -27.0}], "returnBasis": {"accounts": ["sinopac"], "estimated": []},
                "history": [{"totalAssets": 123456}]}

    monkeypatch.setenv("MARKET_AGENT_KEY_SHA256", hashlib.sha256(b"routine").hexdigest())
    monkeypatch.setattr(market, "get_market_dashboard", dashboard)
    monkeypatch.setattr(market.market_brief_service, "get", summary)
    monkeypatch.setattr(market, "_portfolio_history", history)
    monkeypatch.setattr(market, "get_market_dashboard_events", news)
    monkeypatch.setattr(market.market_dashboard_db, "custom_symbols", lambda: [])
    monkeypatch.setattr(market.market_dashboard_db, "watch_symbols", lambda: [])
    monkeypatch.setattr(tw_benchmark, "benchmark_monitor_view", lambda: {"holdings": [{"code": "4444"}], "nodes": []})
    monkeypatch.setattr(tw_benchmark.market_dashboard_db, "latest_auto", lambda: {"positions": [dict(p) for p in POSITIONS]})
    monkeypatch.setattr("maya_sawa.services.market_selection.attach_underlying", lambda rows, quotes=None: rows)

    def verify(token):
        if token != "member":
            raise keycloak.HTTPException(401, "Invalid token")
        return {"sub": "1", "_roles": []}
    monkeypatch.setattr(keycloak, "verify_bearer_token", verify)
    app = FastAPI()
    app.include_router(market.router)
    app.include_router(tw_benchmark.router)
    return TestClient(app)


VISITORS = [{}, {"Authorization": "Bearer expired"}, {"X-Market-Agent-Key": "guess"}]
ALLOWED = [{"Authorization": "Bearer member"}, {"X-Market-Agent-Key": "routine"}]


@pytest.mark.parametrize("path", ["/market/dashboard", "/market/dashboard/brief", "/market/dashboard/events", "/market/benchmark/monitor"])
def test_only_a_signed_in_account_or_a_routine_gets_the_whole_list(client, path):
    for headers in VISITORS:
        answer = client.get(path, headers=headers)
        assert answer.status_code == 200 and "4444" not in answer.text, headers
    for headers in ALLOWED:
        assert "4444" in client.get(path, headers=headers).text, headers


def test_the_return_needs_an_account_and_never_has_an_amount(client):
    for headers in VISITORS + [{"X-Market-Agent-Key": "routine"}]:
        assert client.get("/market/portfolio/returns", headers=headers).status_code == 401
    answer = client.get("/market/portfolio/returns", headers=ALLOWED[0])
    assert answer.json() == {"history": [{"date": "2026-12-25", "returnPercent": -27.0}], "basis": {"accounts": ["sinopac"], "estimated": []}}
    assert "123456" not in answer.text

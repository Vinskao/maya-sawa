"""Long-run value and value for money of the tracked companies (docs/COMPANY_RANKING.md). Fixture: real answers of 2026-12-29."""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.company_ranking_db import CompanyRankingDatabase
from maya_sawa.services import company_ranking as rules, company_ranking_data as data
from maya_sawa.services.market_price_targets import TAIPEI

ANSWERS = json.loads((Path(__file__).parents[1] / "fixtures" / "yahoo_company_figures.json").read_text(encoding="utf-8"))
TODAY = date(2026, 12, 29)


def figures(code):
    return rules.read_company(ANSWERS[code])


def test_the_figures_are_ratios_without_a_currency():
    found = figures("2330")
    assert {key: found[key] for key in rules.LONG + rules.NOW} == {
        "return": 20.6, "growth": 42.4, "cash": 21.1, "safety": 59.6, "earnings": 7.0, "cashYield": 1.9, "growthPrice": 2.48, "revision": 4.9}
    assert found["pe"] == 14.3 and found["sector"] == "Technology" and found["growthExpected"] is True


def test_what_is_not_stated_is_missing_and_never_zero():
    assert figures("000660-KR")["cash"] is None and figures("000660-KR")["cashYield"] is None
    assert figures("ANT-US")["return"] is None
    assert rules.read_company({"quoteSummary": {"result": None}}) is None and rules.read_company({}) is None


def test_a_price_in_dollars_is_not_divided_by_earnings_in_yuan():
    found = figures("BEKE-US")
    assert [found[key] for key in ("earnings", "pe", "cashYield", "growthPrice", "revision")] == [None] * 5 and found["cash"] == 7.3


def test_a_loss_is_a_real_answer_and_ranks_last():
    found = figures("CRWV-US")
    assert found["earnings"] < 0 and found["pe"] is None and found["growthPrice"] is None


def companies(*codes):
    return [{"recordCode": code, "figures": figures(code)} for code in codes or ANSWERS]


def test_a_score_is_the_plain_average_of_beating_the_others():
    rows = {one["recordCode"]: one for one in rules.score(companies())}
    tsmc = rows["2330"]
    assert tsmc["long"] == round(sum(tsmc["ranks"][key] for key in rules.LONG) / 4) and tsmc["both"] == round((tsmc["long"] + tsmc["now"]) / 2)
    assert rows["CRWV-US"]["ranks"]["cashYield"] == 0 and all(0 <= rank <= 100 for one in rows.values() for rank in one["ranks"].values())
    assert rows["F-US"]["long"] < tsmc["long"] and "falling" in rows["F-US"]["flags"] and "loss" in rows["CRWV-US"]["flags"]
    # A memory maker at the top of its cycle looks cheapest of all: the reader is told.
    assert "veryLow" in rows["000660-KR"]["flags"] and "veryLow" not in tsmc["flags"]


def test_fewer_than_three_figures_give_no_score_and_stand_at_the_end():
    rows = rules.score(companies())
    assert rows[-1]["both"] is None and rows[0]["both"] is not None
    beke = next(one for one in rows if one["recordCode"] == "BEKE-US")
    assert beke["now"] is None and beke["both"] is None and beke["kind"] is None and beke["long"] is not None


def test_equal_companies_share_the_middle():
    rows = rules.score([{"recordCode": code, "figures": figures("2330")} for code in "ABC"])
    assert {(one["long"], one["now"]) for one in rows} == {(50, 50)}


def test_a_company_outside_the_group_changes_nobody_elses_score():
    group = {code for code in ANSWERS if code != "F-US"}
    without = {one["recordCode"]: (one["long"], one["now"]) for one in rules.score(companies(*group), group)}
    with_it = {one["recordCode"]: (one["long"], one["now"]) for one in rules.score(companies(), group)}
    assert with_it.pop("F-US") and with_it == without


# ---- which companies ----

GROUPS = [{"id": "foundry", "members": [{"code": "2330", "market": "TW", "name": "台積電"}]}, {"id": "memory", "members": [{"code": "000660", "market": "KR", "name": "SK 海力士"}, {"code": "2408", "market": "TW", "name": "南亞科"}]}]


def test_the_tracking_lists_come_first_and_a_future_counts_as_its_stock():
    found = data.universe(GROUPS, [{"symbol": "2408", "name": "南亞科"}], [{"symbol": "F", "name": "Ford"}], [], [
        {"code": "QFFK6", "underlyingCode": "2330", "market": "TW", "productType": "future", "name": "台積電期", "group": "automatic"},
        {"code": "3529", "market": "TW", "productType": "stock", "name": "力旺", "group": "automatic"},
        {"code": "TXFA7", "market": "TW", "productType": "future", "name": "臺股期貨", "group": "automatic"}])
    assert [(one["recordCode"], one["lists"]) for one in found] == [
        ("2330", ["foundry", "holding"]), ("000660-KR", ["memory"]), ("2408", ["memory", "tw-watch"]), ("F-US", ["us-watch"]), ("3529", ["holding"])]


LISTED = data.universe(GROUPS, [], [{"symbol": "F", "name": "F"}], [], [{"code": "3529", "market": "TW", "productType": "stock", "name": "力旺", "group": "automatic"},
                                                                         {"code": "2330", "market": "TW", "productType": "stock", "name": "台積電", "group": "automatic"}])


def fetch(symbol, modules):
    code = {"2330.TW": "2330", "000660.KS": "000660-KR", "2408.TW": "2408", "F": "F-US", "3529.TWO": "3529"}.get(symbol)
    return ANSWERS[code] if code else {"quoteSummary": {"result": None}}


def collected(before=(), today=TODAY, fetch=fetch):
    return data.collect(LISTED, fetch, list(before), today, {"2330": "TSMC"}, pause=0)


def test_collecting_tries_both_taiwan_boards_and_gives_every_company_an_english_name():
    found = {one["recordCode"]: one for one in collected()}
    assert set(found) == {"2330", "000660-KR", "2408", "F-US", "3529"} and found["3529"]["day"] == "2026-12-29"
    assert found["2330"]["nameEn"] == "TSMC" and found["F-US"]["name"] == found["F-US"]["nameEn"] == "Ford Motor Company"


def test_one_missing_answer_keeps_its_last_figures_for_a_week():
    def broken(symbol, modules):
        if symbol == "F":
            raise OSError("no answer")
        return fetch(symbol, modules)
    before = collected()
    assert next(one for one in collected(before, TODAY + timedelta(days=7), broken) if one["recordCode"] == "F-US")["day"] == "2026-12-29"
    assert all(one["recordCode"] != "F-US" for one in collected(before, TODAY + timedelta(days=8), broken))


def test_when_the_source_is_down_yesterday_stays():
    with pytest.raises(RuntimeError, match="0 of 5"):
        collected(fetch=lambda symbol, modules: {})


def test_visitors_are_not_told_what_is_held_and_everybody_sees_the_same_scores():
    snapshot = {"day": "2026-12-29", "companies": collected()}
    visitor, owner = data.view(snapshot, False), data.view(snapshot, True)
    assert "holding" not in json.dumps(visitor) and "3529" not in {one["recordCode"] for one in visitor["companies"]}
    assert "3529" in {one["recordCode"] for one in owner["companies"]} and visitor["compared"] == owner["compared"] == 4
    scores = lambda board: {one["recordCode"]: (one["long"], one["now"]) for one in board["companies"] if one["recordCode"] != "3529"}
    assert scores(visitor) == scores(owner)


# ---- once a day ----

class Source:
    def __init__(self):
        self.client, self.fetch = self, fetch

    def close(self):
        pass


@pytest.fixture
def ranking(monkeypatch):
    monkeypatch.setattr("maya_sawa.services.english_names.english_names", dict)
    monkeypatch.setattr(data.time, "sleep", lambda seconds: None)
    database = CompanyRankingDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))
    return data.CompanyRanking(database, lambda: LISTED, Source)


def test_it_runs_once_a_day_and_not_again_after_a_deploy(ranking):
    at = lambda day, hour, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=TAIPEI)
    assert ranking.read(False) is None and ranking.due(at(29, 3))            # the very first one does not wait for the morning
    assert ranking.refresh(at(29, 3)) == 5 and ranking.read(False)["day"] == "2026-12-29"
    assert not ranking.due(at(29, 23)) and not ranking.due(at(30, 8, 49)) and ranking.due(at(30, 8, 50))


def test_the_endpoint(ranking, monkeypatch):
    from maya_sawa.api import market
    app = FastAPI()
    app.include_router(market.router)
    monkeypatch.setattr(data, "company_ranking", ranking)
    client = TestClient(app)
    path = f"{market.router.prefix}/dashboard/ranking"
    assert client.get(path).status_code == 503
    ranking.refresh(datetime(2026, 12, 29, 9, tzinfo=TAIPEI))
    body = client.get(path).json()
    assert body["day"] == "2026-12-29" and body["sectors"]["Technology"] == "科技" and len(body["companies"]) == 4 and "holding" not in json.dumps(body)

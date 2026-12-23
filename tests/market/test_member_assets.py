"""Members' own assets (docs/MEMBER_ASSETS.md): nobody sees another's, nothing is saved unseen, the AI can only propose."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import market, member_assets as api
from maya_sawa.core import security
from maya_sawa.core.errors.errors import register_exception_handlers
from maya_sawa.databases.member_assets_db import MemberAssetsDatabase
from maya_sawa.services import member_assets as service, price_fallback
from tests.social.test_publisher_auth import token  # noqa: F401

RESOURCE = "https://tymultiverse.cc/maya-sawa/market/my-assets/mcp"
PRICES = {("TW", "2330"): {"quote": {"close": 1000.0, "timestamp": "2026-12-23T05:30:00+00:00", "changePercent": 1.5}, "bars": []},
          ("US", "AAPL"): {"quote": None, "bars": [{"date": "2026-12-22", "close": 200.0}]},
          ("FX", "USD"): {"quote": {"close": 32.0, "timestamp": "2026-12-23T08:00:00+00:00"}, "bars": []}}


@pytest.fixture
def db():
    return MemberAssetsDatabase(create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}))


@pytest.fixture
def client(monkeypatch, db):
    monkeypatch.setattr(api.Config, "SECURITY_ENABLED", True)
    monkeypatch.setattr(api.Config, "KEYCLOAK_AUTH_SERVER_URL", "https://issuer.test")
    monkeypatch.setattr(api.Config, "KEYCLOAK_REALM", "test")
    monkeypatch.setattr(api.Config, "MEMBER_ASSETS_MCP_URL", RESOURCE)
    monkeypatch.setattr(security.SecurityMiddleware, "_rate_limited", lambda *args: False)
    monkeypatch.setattr(api, "read_prices", lambda keys: {key: PRICES[key] for key in keys if key in PRICES})
    app = FastAPI(root_path="/maya-sawa")
    register_exception_handlers(app)
    app.add_middleware(security.SecurityMiddleware)
    app.include_router(api.router)
    app.include_router(market.router)
    app.dependency_overrides[api.get_db] = lambda: db
    return TestClient(app)


@pytest.fixture
def sign(token):
    def headers(sub="ann", role="member", **claims):
        return {"Authorization": "Bearer " + token(sub=sub, realm_access={"roles": [role]}, **claims)}
    return headers


URL = "/market/my-assets"
TEXT = "帳戶,市場,代號,名稱,數量,平均成本\n永豐,台股,2330,台積電,\"1,000\",800\nIBKR,美股,AAPL,Apple,10,150\n永豐,現金,TWD,,50000,\n"


def save(client, headers, text=TEXT, mode="merge"):
    seen = client.post(URL + "/preview", headers=headers, json={"text": text, "mode": mode}).json()
    assert not seen["errors"]
    return client.put(URL + "/holdings", headers=headers, json={"rows": seen["rows"], "mode": mode, "version": seen["version"]})


def test_only_a_signed_in_account_gets_in(client, sign):
    calls = [("GET", ""), ("DELETE", ""), ("POST", "/preview"), ("PUT", "/holdings"), ("DELETE", "/holdings/x"),
             ("POST", "/proposals/x/confirm"), ("DELETE", "/proposals/x")]
    for method, path in calls:
        assert client.request(method, URL + path, json={}).status_code == 401, path
        assert client.request(method, URL + path, json={}, headers=sign(role="other")).status_code == 403, path


def test_a_preview_saves_nothing_and_a_confirmed_one_is_valued_in_twd(client, sign):
    ann = sign()
    seen = client.post(URL + "/preview", headers=ann, json={"text": TEXT}).json()
    assert [row["code"] for row in seen["changes"]["added"]] == ["2330", "AAPL", "TWD"]
    assert client.get(URL, headers=ann).json()["holdings"] == []
    assert save(client, ann).json() == {"saved": 3}
    answer = client.get(URL, headers=ann)
    mine = answer.json()
    assert answer.headers["cache-control"] == "no-store"
    assert mine["totals"] == {"valueTwd": 1_000_000 + 64_000 + 50_000, "gainTwd": 216_000, "gainPercent": 25.47, "missing": 0}
    assert mine["fx"] == {"USD": {"rate": 32.0, "date": "2026-12-23"}}
    apple = next(row for row in mine["holdings"] if row["code"] == "AAPL")
    assert (apple["price"], apple["priceDate"], apple["gainPercent"]) == (200.0, "2026-12-22", 33.33)


def test_members_never_reach_each_others_assets(client, sign, db):
    ann, ben = sign("ann"), sign("ben")
    save(client, ann)
    held = client.get(URL, headers=ann).json()["holdings"][0]["id"]
    waiting = db.propose("ann", "merge", service.clean_rows([{"market": "TW", "code": "2317", "quantity": 1}])[0])
    assert client.get(URL, headers=ben).json()["holdings"] == [] and client.get(URL, headers=ben).json()["proposals"] == []
    empty = client.get(URL, headers=ben).json()["version"]
    assert client.delete(f"{URL}/holdings/{held}", headers=ben).status_code == 404
    assert client.post(f"{URL}/proposals/{waiting}/confirm", headers=ben, json={"version": empty}).status_code == 404
    assert client.delete(f"{URL}/proposals/{waiting}", headers=ben).status_code == 404
    assert client.delete(URL, headers=ben).status_code == 200
    assert len(client.get(URL, headers=ann).json()["holdings"]) == 3
    assert len(client.get(URL, headers=ann).json()["proposals"]) == 1


def test_the_founder_has_no_second_set_here(client, sign, db):
    founder = sign("boss", role="manage-users")
    assert client.get(URL, headers=founder).json() == {"founder": True}
    assert client.post(URL + "/preview", headers=founder, json={"text": TEXT}).status_code == 403
    assert client.put(URL + "/holdings", headers=founder, json={"rows": [{"market": "TW", "code": "2330", "quantity": 1}], "version": "x"}).status_code == 403
    assert client.delete(URL, headers=founder).status_code == 403
    assert db.subjects() == []


def test_the_account_in_the_body_is_refused(client, sign):
    assert client.post(URL + "/preview", headers=sign(), json={"text": TEXT, "subject": "ben"}).status_code == 422


def test_merge_keeps_what_is_not_listed_and_replace_only_clears_the_listed_accounts(client, sign):
    ann = sign()
    save(client, ann)
    text = "帳戶,市場,代號,數量\n永豐,TW,2330,2000"
    seen = client.post(URL + "/preview", headers=ann, json={"text": text, "mode": "replace"}).json()["changes"]
    assert [row["code"] for row in seen["removed"]] == ["TWD"]          # the same account; IBKR is untouched
    assert seen["changed"][0]["after"]["cost"] == 800                   # a missing cost is kept, not wiped
    save(client, ann, text)
    assert len(client.get(URL, headers=ann).json()["holdings"]) == 3
    save(client, ann, text, "replace")
    assert {row["code"] for row in client.get(URL, headers=ann).json()["holdings"]} == {"2330", "AAPL"}


def test_a_confirmation_of_an_outdated_preview_is_refused(client, sign):
    ann = sign()
    seen = client.post(URL + "/preview", headers=ann, json={"text": TEXT}).json()
    save(client, ann, "市場,代號,數量\nTW,2317,5")
    assert client.put(URL + "/holdings", headers=ann, json={"rows": seen["rows"], "version": seen["version"]}).status_code == 409
    assert [row["code"] for row in client.get(URL, headers=ann).json()["holdings"]] == ["2317"]


def test_a_holding_without_a_price_is_missing_and_never_estimated(client, sign, db):
    ann = sign()
    save(client, ann, TEXT + "永豐,TW,2317,鴻海,1000,100\n")
    mine = client.get(URL, headers=ann).json()
    assert mine["totals"]["missing"] == 1 and mine["totals"]["valueTwd"] == 1_114_000
    assert next(row for row in mine["holdings"] if row["code"] == "2317")["valueTwd"] is None
    read = lambda keys: {key: PRICES[key] for key in keys if key in PRICES}
    assert service.save_days(db, read, "2026-12-24") == 0               # half a total would look like a loss
    client.delete(URL + "/holdings/" + next(row["id"] for row in mine["holdings"] if row["code"] == "2317"), headers=ann)
    assert service.save_days(db, read, "2026-12-24") == service.save_days(db, read, "2026-12-24") == 1
    assert client.get(URL, headers=ann).json()["history"] == [{"date": "2026-12-24", "valueTwd": 1_114_000}]


def test_erase_removes_everything_and_a_late_total_does_not_bring_it_back(client, sign, db):
    ann = sign()
    save(client, ann)
    db.save_day("ann", "2026-12-24", 1)
    db.propose("ann", "merge", [])
    assert client.delete(URL, headers=ann).json() == {"deleted": True}
    db.save_day("ann", "2026-12-25", 1)
    mine = client.get(URL, headers=ann).json()
    assert (mine["holdings"], mine["history"], mine["proposals"]) == ([], [], [])


# ---- Reading what people paste ----

def rows_of(text):
    raw, errors = service.read_text(text)
    rows, wrong = service.clean_rows(raw)
    return [(row["market"], row["code"], row["quantity"], row["cost"]) for row in rows], [item["problem"] for item in errors + wrong]


@pytest.mark.parametrize("text,expected", [
    ("股票代號\t股票名稱\t庫存股數\t成本均價\n2330\t台積電\t1,000\t812.5", ("TW", "2330", 1000, 812.5)),
    ("Symbol,Quantity,Average Cost\nBRK-B,3,\"$1,410.20\"", ("US", "BRK.B", 3, 1410.2)),
    ("整理好了，請確認：\n```csv\n市場,代號,數量,平均成本(元)\n台股,0050,2000,60\n```\n", ("TW", "0050", 2000, 60)),
    ("| 市場 | 代號 | 數量 |\n|---|---|---|\n| HK | 700 | 100 |", ("HK", "0700", 100, None)),
    ("代號,張數,均價\n2317.TW,3,100", ("TW", "2317", 3000, 100)),
    ("\ufeff市場,代號,數量\r\n現金,美元,-1200\r\n", ("CASH", "USD", -1200, None)),
    ("永豐,TW,2330,台積電,1000,800", ("TW", "2330", 1000, 800)),
])
def test_reads_our_format_broker_tables_and_what_an_ai_writes(text, expected):
    assert rows_of(text) == ([expected], [])


@pytest.mark.parametrize("line,problem", [
    ("TW,2330,abc,1", "quantity"), ("TW,2330,-5,1", "quantity"), ("TW,2330,0,1", "quantity"), ("TW,2330,nan,1", "quantity"),
    ("TW,AAPL,1,1", "code"), ("月球,2330,1,1", "market"), (",12,1,1", "market"), ("US,AAPL,1,很多", "cost"), ("OTHER,房子,1,1", "price"),
    ("CASH,XYZ,5,", "currency"),
])
def test_a_wrong_row_is_named_and_not_guessed(line, problem):
    assert rows_of("市場,代號,數量,平均成本\n" + line)[1] == [problem]


def test_the_same_holding_twice_is_reported_instead_of_silently_summed():
    raw, _ = service.read_text("市場,代號,數量\nTW,2330,1\nTW,2330,2")
    rows, errors = service.clean_rows(raw)
    assert len(rows) == 1 and errors == [{"line": 3, "problem": "duplicate", "code": "2330"}]


def test_empty_text_and_too_many_rows():
    assert rows_of("  \n")[1] == ["empty"]
    many = "市場,代號,數量\n" + "\n".join(f"TW,{1000 + n},1" for n in range(201))
    assert rows_of(many)[1] == ["many"]


# ---- The member's own AI ----

def call(client, bearer, rows, mode="merge", name="propose_holdings"):
    return client.post(URL + "/mcp", headers={"Authorization": f"Bearer {bearer}"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {"rows": rows, "mode": mode}}})


def test_the_ai_can_only_propose_and_the_member_confirms(client, sign, token):
    ann, ai = sign(), token(sub="ann", aud=RESOURCE, azp="assets", scope=api.SCOPE)
    save(client, ann)
    listed = client.post(URL + "/mcp", headers={"Authorization": f"Bearer {ai}"}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]
    assert [tool["name"] for tool in listed] == ["propose_holdings"] and listed[0]["annotations"]["readOnlyHint"] is False
    answer = call(client, ai, [{"account": "永豐", "market": "TW", "code": "2330", "quantity": 3000}]).json()["result"]["structuredContent"]
    assert answer["status"] == "waiting_for_confirmation" and answer["changed"] == 1
    assert "1000" not in str(answer) and "800" not in str(answer)        # it is not told what the member holds
    mine = client.get(URL, headers=ann).json()
    assert next(row for row in mine["holdings"] if row["code"] == "2330")["quantity"] == 1000
    waiting = mine["proposals"][0]
    assert waiting["changes"]["changed"][0]["after"]["quantity"] == 3000
    assert client.post(f"{URL}/proposals/{waiting['id']}/confirm", headers=ann, json={"version": mine["version"]}).status_code == 200
    mine = client.get(URL, headers=ann).json()
    assert next(row for row in mine["holdings"] if row["code"] == "2330")["quantity"] == 3000 and mine["proposals"] == []


def test_the_ai_sign_in_opens_nothing_else_and_other_sign_ins_do_not_open_it(client, sign, token):
    ai = {"Authorization": "Bearer " + token(sub="ann", aud=RESOURCE, azp="assets", scope=api.SCOPE)}
    assert client.get(URL, headers=ai).status_code == 401
    assert client.delete(URL, headers=ai).status_code == 401
    assert client.put("/market/dashboard/analysis/2330", headers=ai, json={}).status_code == 401
    row = [{"market": "TW", "code": "2330", "quantity": 1}]
    assert call(client, token(sub="ann", aud=RESOURCE), row).status_code == 403
    assert call(client, token(sub="ann", scope=api.SCOPE), row).status_code == 401
    refused = client.post(URL + "/mcp", json={})
    assert refused.status_code == 401 and "/market/my-assets/.well-known/oauth-protected-resource" in refused.headers["www-authenticate"]
    assert client.get(URL + "/.well-known/oauth-protected-resource").json()["scopes_supported"] == ["assets.propose"]


def test_wrong_rows_and_a_full_queue_store_nothing(client, token, db):
    ai = token(sub="ann", aud=RESOURCE, scope=api.SCOPE)
    assert call(client, ai, [{"market": "TW", "code": "AAPL", "quantity": 1}]).json()["result"]["structuredContent"]["status"] == "invalid"
    assert db.proposals("ann") == []
    for _ in range(6):
        call(client, ai, [{"market": "TW", "code": "2330", "quantity": 1}])
    assert len(db.proposals("ann")) == 5


def test_the_connection_does_not_exist_until_it_is_configured(client, sign, monkeypatch):
    monkeypatch.setattr(api.Config, "MEMBER_ASSETS_MCP_URL", "")
    assert client.post(URL + "/mcp", json={}).status_code == 404
    assert client.get(URL + "/.well-known/oauth-protected-resource").status_code == 404
    assert client.get(URL, headers=sign()).json()["aiAddress"] is None


def test_prices_are_collected_for_member_stocks_without_saying_whose(db, monkeypatch):
    rows = service.clean_rows([{"market": "TW", "code": "2317", "quantity": 1}, {"market": "CASH", "code": "USD", "quantity": 1}])[0]
    db.apply("ann", lambda current: (rows, []))
    assert db.instruments() == {("TW", "2317")}
    asked = []
    def get(url, params=None):
        asked.append(url)
        raise RuntimeError
    with pytest.raises(RuntimeError):
        price_fallback.fetch("FX", "USD", get=get)
    assert "USDTWD" in asked[0]

"""Every written industry comparison is posted on its own, one a day (docs/SERVICE_PROMOTION.md, owner's request of 2026-12-24)."""
import io
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import social_publishing
from maya_sawa.services.social import comparison_promo as promo, service_promo
from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.post_text import LIMITS, build_post
from maya_sawa.services.social.runner import image_urls, run_once

MORNING = datetime(2026, 12, 25, 8, 10, tzinfo=ZoneInfo("Asia/Taipei"))


def item(name, companies=3, summary="三家賣的東西不同。"):
    return {"id": name, "name": f"產業{name}", "revision": 2, "summary": summary, "companies": [f"公司{n}" for n in range(companies)]}


@pytest.fixture
def outbox():
    return SocialOutbox(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "true")


def test_only_written_comparisons_of_current_groups_are_used_largest_first():
    row = lambda code, companies, **change: {"code": code, "revision": 1, "content": json.dumps(
        {"summary": {"zh": "不同。"}, "companies": [{"name": f"c{n}"} for n in range(companies)], **change})}
    rows = [row("AI-OPTICS", 2), row("MEMORY", 5), row("GONE", 3), row("BROKEN", 3, summary=None), {"code": "BAD", "revision": 1, "content": "{"},
            row("A-GROUP-NAME-FAR-TOO-LONG-FOR-A-CAMPAIGN", 3)]
    groups = [{"id": row["code"].lower(), "name": {"zh": row["code"]}} for row in rows if row["code"] != "GONE"]
    assert [found["id"] for found in promo.comparisons(rows, groups)] == ["memory", "ai-optics"]


def test_one_a_day_in_the_morning_until_every_group_had_its_turn():
    items, plan = [item("a"), item("b"), item("c")], []
    for day in range(5):
        found = promo.pick(items, plan, MORNING + timedelta(days=day))
        if found:
            plan.append(found)
            assert promo.pick(items, plan, MORNING + timedelta(days=day, hours=1)) is None
    assert [row["code"] for row in plan] == ["peers.a", "peers.b", "peers.c"]
    assert promo.pick(items, [], MORNING.replace(hour=13)) is None


def test_a_group_comes_back_after_four_weeks_and_only_with_a_new_text():
    plan = [promo.pick([item("a")], [], MORNING)]
    assert promo.pick([item("a", summary="改寫過。")], plan, MORNING + timedelta(days=20)) is None
    assert promo.pick([item("a")], plan, MORNING + timedelta(days=30)) is None
    again = promo.pick([item("a", summary="改寫過。")], plan, MORNING + timedelta(days=30))
    assert (again["code"], again["round"]) == ("peers.a", 2)


def test_the_post_opens_its_own_page_is_counted_and_fits():
    entry = promo.pick([item("ai-optics", 7, "長" * 200)], [], MORNING)
    text = build_post(service_promo.as_source(entry), "threads")
    assert "這 7 家" in text.split("\n")[0]
    assert "https://tymultiverse.cc/tools/peers/ai-optics?utm_source=threads&utm_campaign=ai-optics" in text
    assert text.endswith("非投資建議。") and len(text) <= LIMITS["threads"]
    assert image_urls(service_promo.as_source(entry)) == ["https://tymultiverse.cc/maya-sawa/market/publishing/comparisons/ai-optics/post.png?v=2"]


def test_comparisons_and_the_service_of_the_day_do_not_take_each_others_turn(outbox):
    service = {"id": "peers", "title": "peers?", "path": "/tools/peers", "image": "/assets/tools/peers-post.png", "note": "",
               "posts": [{"id": f"p{n}", "text": "Hook"} for n in range(3)]}
    posted = []
    def run(now):
        return run_once(outbox, sources=lambda since: service_promo.sources(outbox, now, fetch=lambda: [service], visits=lambda: {}, comparisons=lambda: [item("a"), item("b")]),
                        current=lambda kind, code: service_promo.current(outbox, code), now=now, notify=lambda *a: None,
                        publishers={"threads": lambda source: posted.append(source["id"]) or {"id": "1", "url": "u"}})
    for day in range(2):
        for hours in (0, 1, 4, 5):
            run(MORNING + timedelta(days=day, hours=hours))
    assert posted == ["service:peers.a:1", "service:peers.p0:1", "service:peers.b:1", "service:peers.p1:1"]
    view = service_promo.summary(outbox, [service], {"peers": {"sources": {"threads": 2}, "posts": {"a": 2}}}, MORNING + timedelta(days=2))
    assert view["next"]["text"] == "Hook"
    assert next(post for post in view["posts"] if post["angle"] == "a")["visitors"] == 2


def test_trouble_with_the_comparisons_does_not_stop_the_other_posts(outbox):
    def broken():
        raise RuntimeError("database")
    assert service_promo.sources(outbox, MORNING, comparisons=broken) == []


@pytest.mark.parametrize("kind,size", promo.SIZES.items())
@pytest.mark.parametrize("companies", [["聯亞", "Lumentum"], ["萊德光電-KY", "Advantest", "SK 海力士"] * 3 + ["很長的公司名稱股份有限公司"]])
def test_the_picture_keeps_everything_inside(kind, size, companies):
    image = Image.open(io.BytesIO(promo.render({**item("a"), "name": "資訊服務與資安", "companies": companies, "summary": "同樣的題材，不同的生意。" * 16}, kind))).convert("RGB")
    assert image.size == size
    edge = 40
    for box in ((0, 0, size[0], edge), (0, size[1] - edge, size[0], size[1]), (0, 0, edge, size[1]), (size[0] - edge, 0, *size)):
        assert image.crop(box).getcolors() == [((box[2] - box[0]) * (box[3] - box[1]), promo.BG)]


def test_pictures_are_public_and_only_for_known_comparisons(monkeypatch):
    app = FastAPI()
    app.include_router(social_publishing.router)
    client = TestClient(app)
    monkeypatch.setattr(promo, "read_comparisons", lambda: [item("a")])
    assert client.get("/market/publishing/comparisons/a/preview.png").headers["content-type"] == "image/png"
    assert client.get("/market/publishing/comparisons/zzz/preview.png").status_code == 404
    assert client.get("/market/publishing/comparisons/a/huge.png").status_code == 404


def test_the_latest_card_of_a_stock_has_a_fixed_address(monkeypatch):
    app = FastAPI()
    app.include_router(social_publishing.router)
    row = {"productType": "stock", "code": "2330", "name": "台積電", "revision": 7, "updatedAt": "2026-12-24T01:00:00+00:00", "content": "【結論】觀察"}
    monkeypatch.setattr(social_publishing.market_ai_analysis_db, "read", lambda kind, code: {"analysis": row if code == "2330" else None})
    monkeypatch.setattr(social_publishing, "with_company_name", lambda found: found)
    client = TestClient(app)
    assert client.get("/market/publishing/cards/stock/2330/latest.png").status_code == 200
    assert client.get("/market/publishing/cards/stock/9999/latest.png").status_code == 404

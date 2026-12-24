"""Every service of the site is promoted through one system (docs/SERVICE_PROMOTION.md, owner's rule of 2026-12-24)."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.services.social import service_promo as promo
from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.post_text import LIMITS, build_post, postable
from maya_sawa.services.social.runner import image_urls, run_once

TAIPEI = ZoneInfo("Asia/Taipei")
NOON = datetime(2026, 12, 25, 12, 10, tzinfo=TAIPEI)


def service(name, angles=3, note=""):
    return {"id": name, "title": f"{name}?", "path": f"/tools/{name}", "image": f"/assets/tools/{name}-post.png", "note": note,
            "posts": [{"id": f"{name}-{n}", "text": f"Hook {n} of {name}\n\nMore:"} for n in range(angles)]}


@pytest.fixture
def outbox():
    return SocialOutbox(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "true")


def days(services, count, visits=None, start=NOON):
    """The posts of `count` days in a row."""
    plan = []
    for n in range(count):
        entry = promo.pick(services, plan, visits or {}, start + timedelta(days=n))
        if entry:
            plan.append(entry)
    return plan


def test_every_service_gets_its_first_post_before_any_gets_a_second():
    plan = days([service("a"), service("b"), service("c")], 6)
    assert [entry["code"].split(".")[0] for entry in plan] == ["a", "b", "c", "a", "b", "c"]
    assert len({entry["code"] for entry in plan}) == 6


def test_first_posts_follow_the_order_of_the_site_whoever_visited_before():
    services = [service("a"), service("b")]
    assert promo.pick(services, [], {"b": {"visitors": 50, "sources": {"threads": 50}, "posts": {}}}, NOON)["code"] == "a.a-0"


def test_a_new_service_goes_to_the_front_of_the_line():
    plan = days([service("a"), service("b")], 4)
    entry = promo.pick([service("a"), service("b"), service("new")], plan, {}, NOON + timedelta(days=4))
    assert entry["code"] == "new.new-0"


def test_one_post_a_day_and_only_when_people_are_awake():
    services = [service("a"), service("b")]
    first = promo.pick(services, [], {}, NOON)
    assert promo.pick(services, [first], {}, NOON + timedelta(hours=5)) is None
    assert promo.pick(services, [first], {}, NOON + timedelta(days=1, minutes=-5)) is not None
    assert promo.pick(services, [], {}, NOON.replace(hour=3)) is None
    assert promo.pick(services, [], {}, NOON.replace(hour=23)) is None


def test_after_equal_turns_the_service_that_brings_people_goes_first():
    services = [service("a"), service("b")]
    plan = days(services, 2)
    assert promo.pick(services, plan, {"b": {"visitors": 9, "sources": {"threads": 9}, "posts": {}}}, NOON + timedelta(days=2))["code"].startswith("b.")


def test_a_service_nobody_opens_after_three_posts_rests():
    services = [service("quiet", 5), service("loud", 5)]
    visits = {"loud": {"visitors": 4, "sources": {"facebook": 4}, "posts": {}}, "quiet": {"visitors": 30, "sources": {"direct": 30}, "posts": {}}}
    plan = days(services, 6, visits)
    entry = promo.pick(services, plan, visits, NOON + timedelta(days=6))
    assert entry["code"].startswith("loud.")
    assert promo.pick([services[0]], plan, visits, NOON + timedelta(days=6)) is None
    assert promo.pick([services[0]], plan, visits, NOON + timedelta(days=40)) is not None


def test_only_a_post_that_brought_people_is_repeated_and_not_within_thirty_days():
    services = [service("a", 3)]
    visits = {"a": {"visitors": 5, "sources": {"threads": 5}, "posts": {"a-1": 5}}}
    plan = days(services, 3, visits)
    assert promo.pick(services, plan, visits, NOON + timedelta(days=10)) is None
    again = promo.pick(services, plan, visits, NOON + timedelta(days=32))
    assert (again["code"], again["round"]) == ("a.a-1", 2)
    assert promo.pick(services, plan, {"a": {"visitors": 5, "sources": {"threads": 5}, "posts": {}}}, NOON + timedelta(days=32)) is None


def test_the_site_list_is_checked_before_anything_is_posted():
    good = service("fear")
    bad = [{**good, "path": "https://elsewhere.example/x"}, {**good, "id": "a b"}, {**good, "posts": []},
           {**good, "posts": [{"id": "x", "text": "y" * 500}]}, {**good, "image": "//elsewhere.example/x.png"}, "text"]
    assert promo.valid_services({"services": [good, *bad]}) == [good]
    assert promo.valid_services({}) == []


def source(entry):
    return promo.as_source(entry)


def test_the_post_carries_a_countable_address_and_fits_every_platform():
    entry = promo.pick([service("fear", note="僅供研究參考，非投資建議。")], [], {}, NOON)
    text = build_post(source(entry), "threads")
    assert "https://tymultiverse.cc/tools/fear?utm_source=threads&utm_campaign=fear-0" in text
    assert text.endswith("僅供研究參考，非投資建議。") and len(text) <= LIMITS["threads"]
    # Instagram captions have no links: the address is written to be typed.
    assert "tymultiverse.cc/tools/fear\n" in build_post(source(entry), "instagram") + "\n"
    assert "utm_" not in build_post(source(entry), "instagram")
    assert image_urls(source(entry)) == ["https://tymultiverse.cc/assets/tools/fear-post.png"]
    assert postable([source(entry)], set()) == [source(entry)]


def test_a_day_goes_out_once_on_every_channel(outbox):
    fetched, posted = [], []

    def fetch():
        fetched.append(1)
        return [service("fear"), service("race")]

    def run(now):
        publishers = {name: (lambda s, name=name: posted.append((name, s["id"])) or {"id": "1", "url": "u"}) for name in ("threads", "facebook")}
        return run_once(outbox, sources=lambda since: promo.sources(outbox, now, fetch=fetch, visits=lambda: {}),
                        current=lambda kind, code: promo.current(outbox, code), publishers=publishers, now=now, notify=lambda *a: None)
    run(NOON)
    run(NOON + timedelta(minutes=10))
    assert sorted(posted) == [("facebook", "service:fear.fear-0:1"), ("threads", "service:fear.fear-0:1")]
    assert len(fetched) == 1  # the site is asked once a day, not on every sweep
    run(NOON + timedelta(days=1))
    assert {entry for _, entry in posted} == {"service:fear.fear-0:1", "service:race.race-0:1"}


def test_nothing_is_planned_while_switched_off_or_while_the_site_does_not_answer(outbox, monkeypatch):
    def broken():
        raise httpx.ConnectError("down")
    assert promo.sources(outbox, NOON, fetch=broken, visits=lambda: {}) == []
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "false")
    assert promo.sources(outbox, NOON, fetch=lambda: [service("fear")], visits=lambda: {}) == []
    assert promo.plan(outbox) == []


def test_switching_off_drops_a_post_that_is_still_waiting(outbox, monkeypatch):
    entry = promo.pick([service("fear")], [], {}, NOON)
    promo.save_plan(outbox, [entry])
    outbox.ensure("service:fear.fear-0:1", ["threads"], NOON)
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "false")
    posted = []
    run_once(outbox, sources=lambda since: promo.sources(outbox, NOON), current=lambda kind, code: promo.current(outbox, code),
             publishers={"threads": lambda s: posted.append(s) or {}}, now=NOON, notify=lambda *a: None)
    assert posted == [] and outbox.posts()[0]["state"] == "superseded"


def test_reactions_are_read_per_post_and_a_new_reply_is_reported_once(outbox):
    entry = promo.pick([service("fear")], [], {}, NOON)
    promo.save_plan(outbox, [entry])
    outbox.ensure("service:fear.fear-0:1", ["threads", "facebook", "instagram"], NOON)
    for channel in ("threads", "facebook", "instagram"):
        outbox.claim("service:fear.fear-0:1", channel, NOON)
        outbox.published("service:fear.fear-0:1", channel, f"{channel}-1", f"https://{channel}.test/1")
    replies = {"n": 0}

    def handler(request):
        if "threads-1/insights" in request.url.path:
            return httpx.Response(200, json={"data": [{"name": "views", "values": [{"value": 120}]}, {"name": "likes", "values": [{"value": 4}]},
                                                      {"name": "replies", "values": [{"value": replies["n"]}]}, {"name": "reposts", "values": [{"value": 1}]}]})
        if "facebook-1" in request.url.path:
            return httpx.Response(200, json={"likes": {"summary": {"total_count": 2}}, "comments": {"summary": {"total_count": 0}}, "shares": {"count": 3}})
        return httpx.Response(400, json={"error": {"message": "no", "code": 100}})
    client, told = httpx.Client(transport=httpx.MockTransport(handler)), []
    tokens = {"threads": "t", "facebook": "f", "instagram": "i"}
    read = lambda now: promo.refresh_reactions(outbox, tokens, now, notify=lambda title, body: told.append((title, body)), client=client)
    assert read(NOON) == 2
    replies["n"] = 2
    read(NOON + timedelta(hours=6))
    read(NOON + timedelta(hours=12))
    assert len(told) == 1 and "https://threads.test/1" in told[0][1] and "2" in told[0][1]
    post = promo.summary(outbox, [service("fear")], {"fear": {"visitors": 3, "users": 1, "posts": {"fear-0": 2}}}, NOON)["posts"][0]
    assert post["visitors"] == 2
    assert post["channels"]["threads"] == {"state": "published", "url": "https://threads.test/1", "views": 120, "likes": 4, "replies": 2, "reposts": 1}
    assert post["channels"]["facebook"]["likes"] == 2
    assert "likes" not in post["channels"]["instagram"]  # not readable is not zero


def test_the_owner_sees_what_comes_next(outbox):
    view = promo.summary(outbox, [service("fear"), service("race")], {}, NOON.replace(hour=1))
    assert view["enabled"] is True and view["posts"] == []
    assert view["next"]["title"] == "fear?" and view["next"]["text"].startswith("Hook 0")


def test_a_broken_plan_is_treated_as_empty(outbox):
    outbox.set(promo.PLAN, "not json")
    assert promo.plan(outbox) == []
    outbox.set(promo.PLAN, json.dumps({"a": 1}))
    assert promo.plan(outbox) == []

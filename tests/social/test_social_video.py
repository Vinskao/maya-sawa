"""A film goes out as a real video (docs/SERVICE_PROMOTION.md, owner's request of 2026-12-25). Request shapes follow the
platforms' documents read that day; nothing here was ever sent, so the first real post is the live check."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.services.social import service_promo as promo
from maya_sawa.services.social.linkedin import LinkedIn
from maya_sawa.services.social.meta import Ambiguous, FacebookPage, Instagram, Rejected, Threads
from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.runner import image_urls, post_parts, run_once

FILM = "https://tymultiverse.cc/assets/media/product-intro-tall.mp4?v=3"
PICTURE = ["https://tymultiverse.cc/assets/tools/intro-post.png"]
NOON = datetime(2026, 12, 25, 12, 10, tzinfo=ZoneInfo("Asia/Taipei"))


def server(routes, calls):
    """Answers in order: a list is used up one by one, its last entry stays."""
    def handler(request):
        calls.append((request.method, request.url.path, dict(httpx.QueryParams(request.content.decode("latin-1"))), request))
        answer = routes[f"{request.method} {request.url.path}"]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---- Threads and Instagram: a container that is processed first ----

def test_threads_waits_until_the_film_is_processed():
    calls, naps = [], []
    routes = {"POST /v1.0/111/threads": {"id": "178"}, "GET /v1.0/178": [{"status": "IN_PROGRESS"}] * 14 + [{"status": "FINISHED"}],
              "POST /v1.0/111/threads_publish": {"id": "179"}, "GET /v1.0/179": {"permalink": "https://www.threads.com/p/1"}}
    result = Threads("111", "tok", server(routes, calls), sleep=naps.append).publish("hello", PICTURE, FILM)
    assert result == {"id": "179", "url": "https://www.threads.com/p/1"}
    made = calls[0][2]
    assert (made["media_type"], made["video_url"], made["text"]) == ("VIDEO", FILM, "hello") and "image_url" not in made
    assert 60 < sum(naps) <= 300   # a picture is ready in seconds, a film may take minutes: the documents say up to five


def test_a_film_the_platform_cannot_use_is_rejected_with_its_reason_and_nothing_is_published():
    calls = []
    routes = {"POST /v1.0/111/threads": {"id": "178"}, "GET /v1.0/178": {"status": "ERROR", "error_message": "FAILED_PROCESSING_VIDEO"}}
    with pytest.raises(Rejected, match="FAILED_PROCESSING_VIDEO"):
        Threads("111", "tok", server(routes, calls), sleep=lambda s: None).publish("hello", PICTURE, FILM)
    assert not any(path.endswith("threads_publish") for _, path, *_ in calls)


def test_instagram_makes_a_reel_that_also_shows_in_the_feed():
    calls = []
    routes = {"POST /v23.0/555/media": {"id": "444"}, "GET /v23.0/444": [{"status_code": "IN_PROGRESS"}, {"status_code": "FINISHED"}],
              "POST /v23.0/555/media_publish": {"id": "666"}, "GET /v23.0/666": {"permalink": "https://www.instagram.com/reel/x/"}}
    assert Instagram("555", "tok", server(routes, calls), sleep=lambda s: None).publish("caption", PICTURE, FILM)["id"] == "666"
    made = calls[0][2]
    assert (made["media_type"], made["video_url"], made["caption"], made["share_to_feed"]) == ("REELS", FILM, "caption", "true")
    assert 0 < int(made["thumb_offset"]) < 5000   # the cover: the presenter with a name, not an empty first frame


# ---- Facebook: one call ----

@pytest.mark.parametrize("answer, url", [
    ({"permalink_url": "/222/videos/900/"}, "https://www.facebook.com/222/videos/900/"),   # the Video node gives a path
    ({"permalink_url": "https://www.facebook.com/reel/900"}, "https://www.facebook.com/reel/900"),
    (httpx.Response(400, json={"error": {"code": 100, "message": "no such field"}}), "https://www.facebook.com/222/videos/900"),
])
def test_the_page_posts_the_film_from_its_address(answer, url):
    calls = []
    page = FacebookPage("222", "tok", server({"POST /v23.0/222/videos": {"id": "900"}, "GET /v23.0/900": answer}, calls))
    assert page.publish("hello", PICTURE, FILM) == {"id": "900", "url": url}
    assert calls[0][2]["file_url"] == FILM and calls[0][2]["description"] == "hello"
    assert [path for _, path, *_ in calls] == ["/v23.0/222/videos", "/v23.0/900"]   # no picture post next to it


def test_a_page_that_does_not_answer_in_time_is_never_sent_twice():
    with pytest.raises(Ambiguous):
        FacebookPage("222", "tok", server({"POST /v23.0/222/videos": httpx.ReadTimeout("slow")}, [])).publish("hello", PICTURE, FILM)


# ---- LinkedIn: upload, then the post ----

def test_linkedin_uploads_the_film_without_the_token_and_posts_it_as_a_video():
    calls = []
    upload = {"value": {"asset": "urn:li:digitalmediaAsset:C5", "uploadMechanism": {
        "com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest": {"uploadUrl": "https://api.linkedin.com/upload/1", "headers": {}}}}}
    routes = {"GET /assets/media/product-intro-tall.mp4": httpx.Response(200, content=b"FILM"), "POST /v2/assets": upload,
              "PUT /upload/1": httpx.Response(201), "POST /v2/ugcPosts": httpx.Response(201, json={}, headers={"X-RestLi-Id": "urn:li:ugcPost:7"})}
    result = LinkedIn("urn:li:person:42", "tok", server(routes, calls)).publish("hello", PICTURE, FILM)
    assert result["id"] == "urn:li:ugcPost:7"
    requests = {f"{method} {path}": request for method, path, _, request in calls}
    assert json.loads(requests["POST /v2/assets"].content)["registerUploadRequest"]["recipes"] == ["urn:li:digitalmediaRecipe:feedshare-video"]
    put = requests["PUT /upload/1"]
    assert put.content == b"FILM" and "authorization" not in put.headers and put.headers["content-type"] == "application/octet-stream"
    content = json.loads(requests["POST /v2/ugcPosts"].content)["specificContent"]["com.linkedin.ugc.ShareContent"]
    assert content["shareMediaCategory"] == "VIDEO" and content["media"] == [{"status": "READY", "media": "urn:li:digitalmediaAsset:C5"}]
    assert len(calls) == 4   # the picture is not uploaded as well


# ---- the promotion: a film waits for its own switch ----

def service(name, **more):
    return {"id": name, "title": f"{name}?", "path": f"/tools/{name}", "image": f"/assets/tools/{name}-post.png", "note": "",
            "posts": [{"id": f"{name}-0", "text": "Hook\n\nMore:"}], **more}


INTRO = service("intro", video="/assets/media/product-intro-tall.mp4?v=3")


@pytest.fixture
def outbox(monkeypatch):
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "true")
    monkeypatch.delenv("SERVICE_PROMOTION_VIDEO_ENABLED", raising=False)
    return SocialOutbox(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


def test_only_a_film_of_our_own_is_accepted():
    assert promo.valid_services({"services": [INTRO]}) == [INTRO]
    for wrong in ("https://elsewhere.example/a.mp4", "/assets/media/../x.mp4", "/assets/media/a.mov", "/assets/media/a.mp4?next=//x", 5, ""):
        assert promo.valid_services({"services": [{**INTRO, "video": wrong}]}) == []


def test_a_film_waits_while_its_switch_is_off_and_the_other_services_go_on(outbox):
    found = promo.sources(outbox, NOON, fetch=lambda: [INTRO, service("fear")], visits=lambda: {})
    assert [source["code"] for source in found] == ["fear.fear-0"]


def test_the_owner_sees_the_same_next_post_that_will_go_out(outbox, monkeypatch):
    services = [INTRO, service("fear")]
    assert promo.summary(outbox, services, {}, NOON)["next"]["title"] == "fear?"
    monkeypatch.setenv("SERVICE_PROMOTION_VIDEO_ENABLED", "true")
    assert promo.summary(outbox, services, {}, NOON)["next"]["title"] == "intro?"


def test_switched_on_every_channel_gets_the_film_once_and_switching_off_drops_what_waits(outbox, monkeypatch):
    monkeypatch.setenv("SERVICE_PROMOTION_VIDEO_ENABLED", "true")
    sent = []

    def run(now, channels):
        publishers = {name: lambda source, name=name: sent.append((name, *post_parts(source, name))) or {"id": "1", "url": "u"} for name in channels}
        return run_once(outbox, sources=lambda since: promo.sources(outbox, now, fetch=lambda: [INTRO], visits=lambda: {}),
                        current=lambda kind, code: promo.current(outbox, code), publishers=publishers, now=now, notify=lambda *a: None)
    run(NOON, ["threads"])
    run(NOON, ["threads"])
    assert [(name, pictures, film) for name, _, pictures, film in sent] == [("threads", PICTURE, FILM)]
    assert "https://tymultiverse.cc/tools/intro?utm_source=threads" in sent[0][1]
    monkeypatch.setenv("SERVICE_PROMOTION_VIDEO_ENABLED", "false")
    run(NOON, ["threads", "linkedin"])
    assert len(sent) == 1


def test_posts_without_a_film_go_out_as_before():
    source = {**service("fear"), "productType": "service", "code": "fear.fear-0", "text": "Hook", "revision": 1}
    assert post_parts(source, "threads")[1:] == (image_urls(source), None)
    macro = {"productType": "macro", "code": "US", "revision": 9, "title": "t", "content": "c", "updatedAt": "2026-12-25T00:00:00+00:00"}
    assert post_parts(macro, "threads")[2] is None


def test_the_numbers_of_a_film_on_facebook_are_read_without_the_field_it_lacks():
    calls = []
    client = server({"GET /v23.0/900": {"likes": {"summary": {"total_count": 4}}, "comments": {"summary": {"total_count": 1}}}}, calls)
    assert promo._read("facebook", "900", "tok", client) == {"likes": 4, "replies": 1, "reposts": 0}
    assert "shares" not in calls[0][3].url.params["fields"]
    promo._read("facebook", "222_333", "tok", server({"GET /v23.0/222_333": {}}, calls))
    assert "shares" in calls[1][3].url.params["fields"]

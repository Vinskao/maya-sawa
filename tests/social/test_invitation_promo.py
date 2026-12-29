"""The daily reading goes out as a seminar invitation: its picture and its place in the promotion system (docs/INVITATIONS.md)."""
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.services import invitation
from maya_sawa.services.market_presenters import SPEAKERS
from maya_sawa.services.social import invitation_promo as promo, service_promo
from maya_sawa.services.social.outbox import SocialOutbox
from maya_sawa.services.social.post_text import LIMITS, build_post
from maya_sawa.services.social.runner import image_urls, run_once

READY = datetime(2026, 12, 24, 10, 20, tzinfo=ZoneInfo("Asia/Taipei"))
ROW = json.loads((Path(__file__).parents[1] / "fixtures" / "daily_readings.json").read_text(encoding="utf-8"))[0]


def item(**changes):
    row = {**ROW, **changes}
    return invitation.build(row, row["recording"])


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SERVICE_PROMOTION_ENABLED", "true")
    monkeypatch.setenv("INVITATION_PROMOTION_ENABLED", "true")


@pytest.fixture
def outbox():
    return SocialOutbox(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))


def test_the_invitation_goes_out_once_when_the_recording_is_ready():
    found = promo.pick(item(), [], READY)
    assert found["code"] == "reading.invite-2026-12-24" and found["round"] == 1 and found["path"] == "/tools/reading/2026-12-24"
    assert promo.pick(item(), [found], READY + timedelta(hours=1)) is None
    assert promo.pick(item(recording=None), [], READY) is None              # a link that cannot be listened to yet
    assert promo.pick(None, [], READY) is None


def test_only_todays_reading_and_only_during_the_day():
    assert promo.pick(item(), [], READY + timedelta(days=1)) is None
    assert promo.pick(item(), [], READY.replace(hour=20)) is None


def test_the_post_lists_who_speaks_about_what_and_from_when():
    source = service_promo.as_source(promo.pick(item(), [], READY))
    text = build_post(source, "threads")
    assert "0:00 Maya｜台股融資緩衝快用完\n1:13 陳子晴｜利率沒有再升，也還沒鬆\n2:04 Uiobbeci｜聯亞：賣壓比大盤重，關鍵在存貨" in text
    assert "結語" not in text and "約 7 分鐘" in text
    assert "https://tymultiverse.cc/tools/reading/2026-12-24?utm_source=threads&utm_campaign=invite-2026-12-24" in text
    assert "AI 研究團隊" in text and "合成" not in text and text.endswith("非投資建議。")
    assert len(text) <= LIMITS["threads"]
    assert image_urls(source) == ["https://tymultiverse.cc/maya-sawa/market/publishing/invitations/2026-12-24/post.png"]


def test_the_post_names_as_many_speakers_as_it_announces():
    rows = json.loads((Path(__file__).parents[1] / "fixtures" / "daily_readings.json").read_text(encoding="utf-8"))
    row = next(row for row in rows if row["day"] == "2026-12-25")
    text = promo.text_of(invitation.build(row, row["recording"]))
    assert "兩位 AI 研究員和一位 AI 基金經理人" in text and "0:00 Maya｜開場\n0:34 陳子晴｜反彈減輕追繳壓力\n0:50 Uiobbeci｜聯亞與網通股出現分歧" in text


def test_a_long_programme_still_fits_threads():
    long = item()
    long["programme"] = [{**part, "topic": "很長的主題" * 12} for part in long["programme"]] * 4
    assert len(build_post(service_promo.as_source(promo.pick(long, [], READY)), "threads")) <= LIMITS["threads"]


def posted(outbox, now, sent):
    return run_once(outbox, sources=lambda since: service_promo.sources(outbox, now, fetch=lambda: [], visits=lambda: {}, comparisons=lambda: [], cards=lambda: [],
                                                                        invitation=lambda: item()),
                    current=lambda kind, code: service_promo.current(outbox, code, now), now=now, notify=lambda *a: None,
                    publishers={"threads": lambda source: sent.append(source["code"]) or {"id": "1", "url": "u"}})


def test_it_is_a_series_of_its_own_in_the_promotion_system(outbox, monkeypatch):
    sent = []
    posted(outbox, READY, sent)
    posted(outbox, READY + timedelta(minutes=10), sent)
    assert sent == ["reading.invite-2026-12-24"]
    assert service_promo.due_today(service_promo.plan(outbox), READY.replace(hour=12))   # the service of the day keeps its turn


def test_switched_off_nothing_is_chosen_and_a_waiting_one_is_dropped(outbox, monkeypatch):
    monkeypatch.setenv("INVITATION_PROMOTION_ENABLED", "false")
    sent = []
    posted(outbox, READY, sent)
    assert sent == [] and service_promo.plan(outbox) == []
    monkeypatch.setenv("INVITATION_PROMOTION_ENABLED", "true")
    entry = promo.pick(item(), [], READY)
    service_promo.save_plan(outbox, [entry])
    assert service_promo.current(outbox, entry["code"], READY)["code"] == entry["code"]
    # "Today's reading" is wrong tomorrow, so an invitation that could not go out is not sent late.
    assert service_promo.current(outbox, entry["code"], READY + timedelta(days=1)) is None
    monkeypatch.setenv("INVITATION_PROMOTION_ENABLED", "false")
    assert service_promo.current(outbox, entry["code"], READY) is None


def picture(kind, **changes):
    found = item(**changes)
    return Image.open(io.BytesIO(promo.render(found, kind)))


@pytest.mark.parametrize("kind,size", [("post", (1080, 1350)), ("preview", (1200, 630)), ("line", (1024, 676))])
@pytest.mark.parametrize("speakers", [["maya"] * 13, ["maya"] * 6 + ["chin"] * 7, None])
def test_every_size_draws_one_two_or_three_speakers(kind, size, speakers):
    image = picture(kind, **({"speakers": speakers} if speakers else {}))
    assert image.size == size and image.format == "PNG"
    assert image.convert("RGB").getpixel((3, 3)) == promo.BG


SEVEN = ["maya", "maya", "kagura", "shuan", "chin", "chin", "yui", "yui", "doire", "doire", "uiobbeci", "uiobbeci", "maya"]


@pytest.mark.parametrize("speakers", [["maya"] * 5 + ["shuan"] * 2 + ["chin"] * 3 + ["maya"] * 3, ["maya"] * 3 + ["shuan"] * 2 + ["chin"] * 2 + ["doire"] * 3 + ["uiobbeci"] * 3, SEVEN])
@pytest.mark.parametrize("kind", ["post", "preview", "line"])
def test_every_speaker_up_to_seven_has_a_face_on_every_size(kind, speakers, monkeypatch):
    drawn, real = [], promo._Page.photo

    def photo(page, who, at, width):
        drawn.append((who, *at, width))
        real(page, who, at, width)
    monkeypatch.setattr(promo._Page, "photo", photo)
    promo._drawn.cache_clear()
    picture(kind, speakers=speakers, recording={**ROW["recording"], "voice": "none"})
    width, height = promo.SIZES[kind]
    assert sorted(one[0] for one in drawn) == sorted(set(speakers))
    assert all(x >= 0 and y >= 0 and x + wide <= width and y + wide * 1.25 <= height and wide >= 100 for _, x, y, wide in drawn)
    for index, (_, x, y, wide) in enumerate(drawn):                      # no face covers another one
        assert all(x + wide <= x2 or x2 + wide2 <= x or y + wide * 1.25 <= y2 or y2 + wide2 * 1.25 <= y for _, x2, y2, wide2 in drawn[index + 1:])


def test_the_line_up_is_said_by_job():
    say = lambda *ids: promo._line_up([{"id": who} for who in ids])
    assert say(*dict.fromkeys(SEVEN)) == "兩位 AI 研究員、四位研究助理和一位 AI 基金經理人"
    assert say("maya", "shuan", "chin") == "一位 AI 研究員、一位研究助理和一位 AI 基金經理人"
    assert say("maya", "chin") == "一位 AI 研究員和一位 AI 基金經理人" and say("chin", "uiobbeci") == "兩位 AI 研究員"


def test_a_title_breaks_at_its_comma_not_inside_a_word():
    measure = lambda text, size: len(text) * size
    assert promo.title_lines("融資追繳升溫，聯亞與網通看庫存變現", 72, 40, 936, 210, measure)[1] == ["融資追繳升溫，", "聯亞與網通看庫存變現"]
    # Too long for one line per clause: ordinary wrapping, still inside the box.
    size, lines = promo.title_lines("很長" * 30 + "，短", 72, 40, 936, 210, measure)
    assert all(len(line) * size <= 936 for line in lines) and len(lines) * size * 1.26 <= 215 + size
    assert promo.title_lines("一行就好", 72, 40, 936, 210, measure) == (72, ["一行就好"])


def test_each_researcher_has_a_portrait_in_business_wear():
    for who in SPEAKERS:
        assert Image.open(promo.PORTRAITS / f"{who}.jpg").size == (640, 800)


def test_line_takes_the_picture():
    """LINE: a Flex picture is at most 1024 × 1024 and loads quickly below 1 MB."""
    assert max(promo.SIZES["line"]) <= 1024 and len(promo.render(item(), "line")) < 1_000_000

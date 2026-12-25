"""What the page of one reading and the shared pictures are made of (docs/INVITATIONS.md)."""
import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import invitations as api
from maya_sawa.databases.daily_maya_db import DailyMayaDatabase
from maya_sawa.databases.market_audio_db import MarketAudioDatabase
from maya_sawa.services import invitation

EPISODES = json.loads((Path(__file__).parents[1] / "fixtures" / "daily_readings.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 24, 2, 14, tzinfo=timezone.utc)


@pytest.fixture
def stores(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    readings, audio = DailyMayaDatabase(engine), MarketAudioDatabase(engine)
    monkeypatch.setattr(invitation, "stores", lambda: (readings, audio))
    return readings, audio


@pytest.fixture
def client(stores):
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def approve(stores, row, record=True):
    readings, audio = stores
    saved, _ = readings.submit(row["day"], row["content"], ["macro:US:36"], NOW, title=row["title"], reading=row["reading"], speakers=row["speakers"])
    readings.review(saved["id"], "approved", "內部審稿備註：持股清單", NOW)
    if record:
        audio.save("daily", saved["id"], 1, row["content"], b"x" * row["recording"]["size"], "audio/mpeg", row["recording"]["voice"])
    return saved["id"]


def test_one_reading_with_its_speakers_programme_text_and_recording(client, stores):
    code = approve(stores, EPISODES[0])
    body = client.get("/market/invitations/2026-12-24").json()
    assert [person["id"] for person in body["speakers"]] == ["maya", "chin", "uiobbeci"] and body["programme"][1]["at"] == 73
    assert body["audio"] == f"/maya-sawa/market/audio/daily/{code}/1" and body["seconds"] == 401
    assert body["reading"].startswith("大家早安。")
    assert "備註" not in json.dumps(body, ensure_ascii=False)   # the reviewer's notes name our own positions
    assert client.get("/market/invitations/latest").json()["day"] == "2026-12-24"


def test_before_the_recording_is_ready_the_page_already_has_its_speakers(client, stores):
    approve(stores, EPISODES[0], record=False)
    body = client.get("/market/invitations/2026-12-24").json()
    assert body["audio"] is None and body["seconds"] is None and len(body["speakers"]) == 3
    picture = client.get("/market/publishing/invitations/2026-12-24/preview.png")
    assert picture.status_code == 200 and "max-age=300" in picture.headers["cache-control"]   # the one with the times comes in a minute


def test_the_list_has_the_days_with_an_invitation_newest_first(client, stores):
    for row in EPISODES:
        approve(stores, row)
    assert [row["day"] for row in client.get("/market/invitations").json()["items"]] == ["2026-12-25", "2026-12-24"]   # older days had a weekday presenter
    assert client.get("/market/invitations").json()["items"][0]["speakers"] == ["maya", "chin", "uiobbeci"]


@pytest.mark.parametrize("address", ["/market/invitations/2026-12-23", "/market/invitations/2026-02-31", "/market/invitations/today",
                                     "/market/publishing/invitations/2026-12-24/huge.png", "/market/publishing/invitations/2020-01-01/post.png"])
def test_unknown_days_and_sizes_are_not_found(client, stores, address):
    for row in EPISODES:
        approve(stores, row)
    assert client.get(address).status_code == 404


def test_the_pictures(client, stores):
    approve(stores, EPISODES[0])
    for shape, size in (("post", (1080, 1350)), ("preview", (1200, 630)), ("line", (1024, 676))):
        answer = client.get(f"/market/publishing/invitations/2026-12-24/{shape}.png")
        assert answer.headers["content-type"] == "image/png" and Image.open(io.BytesIO(answer.content)).size == size
        assert "max-age=86400" in answer.headers["cache-control"]

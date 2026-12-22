"""The photo behind shared runs."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import site_photo
from maya_sawa.databases.site_photo_db import SitePhotoDatabase


def segment(marker, body):
    return bytes([0xFF, marker]) + (len(body) + 2).to_bytes(2, "big") + body


PICTURE = segment(0xDB, b"table") + segment(0xDA, b"scan") + b"pixels\xff\xd9"
PHOTO = b"\xff\xd8" + segment(0xE1, b"Exif GPS 25.03,121.56") + segment(0xFE, b"comment") + PICTURE


@pytest.fixture
def app(monkeypatch):
    db = SitePhotoDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))
    monkeypatch.setattr(site_photo, "photos", lambda: db)
    app = FastAPI()
    app.include_router(site_photo.router)
    return app


def test_only_the_owner_replaces_it_and_everyone_reads_it_without_location(app):
    def refuse():
        raise HTTPException(status_code=403)

    client = TestClient(app)
    assert client.get("/site-photo/run").status_code == 404
    app.dependency_overrides[site_photo.require_manage_users_request] = refuse
    assert client.put("/site-photo/run", content=PHOTO).status_code == 403
    assert client.delete("/site-photo/run").status_code == 403
    app.dependency_overrides[site_photo.require_manage_users_request] = lambda: {}
    assert client.put("/site-photo/run", content=PHOTO).status_code == 200
    app.dependency_overrides.clear()
    got = client.get("/site-photo/run")
    assert got.headers["content-type"] == "image/jpeg" and got.content == b"\xff\xd8" + PICTURE
    assert client.get("/site-photo/run", headers={"If-None-Match": got.headers["etag"]}).status_code == 304


def test_refuses_other_files_sizes_and_slots(app):
    app.dependency_overrides[site_photo.require_manage_users_request] = lambda: {}
    client = TestClient(app)
    assert client.put("/site-photo/run", content=b"<svg onload=x>").status_code == 422
    assert client.put("/site-photo/run", content=b"\xff\xd8\xff" + b"0" * site_photo.MAX_BYTES).status_code == 413
    assert client.put("/site-photo/other", content=PHOTO).status_code == 404


def test_without_a_token_nothing_is_written(app):
    assert TestClient(app).put("/site-photo/run", content=PHOTO).status_code in (401, 403)

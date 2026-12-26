"""2026-12-23: a finished share video is kept, so the next person does not wait for it to be made again."""
import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api import run_film
from maya_sawa.core.config.config import Config
from maya_sawa.databases import run_film_db

FILM = b"\x00\x00\x00\x20ftypisom" + b"frames"
URL = "/run-film/run-1/zh?v=1-12.39-12824"


@pytest.fixture
def app(monkeypatch):
    db = run_film_db.RunFilmDatabase(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))
    monkeypatch.setattr(run_film, "films", lambda: db)

    async def runs():
        return {"run-1", *(f"r{i}" for i in range(9))}
    monkeypatch.setattr(run_film, "public_runs", runs)
    app = FastAPI()
    app.include_router(run_film.router)
    app.dependency_overrides[run_film.film_writer] = lambda: {}
    return app


def test_the_owner_stores_a_film_once_and_everyone_reads_it(app):
    client = TestClient(app)
    assert client.get(URL).status_code == 404 and client.head(URL).status_code == 404
    assert client.put(URL, content=FILM).status_code == 200
    assert client.head(URL).status_code == 200 and client.head(URL).content == b""
    app.dependency_overrides.clear()
    got = client.get(URL)
    assert got.content == FILM and got.headers["content-type"] == "video/mp4"
    assert client.get(URL.replace("12.39", "12.40")).status_code == 404   # the run was corrected: this film is out of date
    assert client.get(URL.replace("/zh", "/en")).status_code == 404
    assert client.put(URL, content=FILM).status_code in (401, 403)


def test_a_visitor_without_the_role_cannot_store(app):
    def refuse():
        raise HTTPException(status_code=403)
    app.dependency_overrides[run_film.film_writer] = refuse
    assert TestClient(app).put(URL, content=FILM).status_code == 403


def test_a_hidden_run_hides_its_film_and_an_unknown_state_shows_nothing(app, monkeypatch):
    client = TestClient(app)
    client.put(URL, content=FILM)

    async def none():
        return set()

    async def down():
        raise httpx.ConnectError("down")
    monkeypatch.setattr(run_film, "public_runs", none)
    assert client.get(URL).status_code == 404
    monkeypatch.setattr(run_film, "public_runs", down)
    assert client.get(URL).status_code == 503


def test_a_film_of_the_usual_size_fits():
    # The cloud job's film of 2026-12-22 was 37.4 MB and was refused every night by the old limit of 30 MB.
    assert run_film.MAX_BYTES >= 45 * 1024 * 1024


def test_refuses_other_files_sizes_and_names(app, monkeypatch):
    client = TestClient(app)
    assert client.put(URL, content=b"<svg onload=x>").status_code == 422
    assert client.put(URL.replace("/zh", "/fr"), content=FILM).status_code == 422
    monkeypatch.setattr(run_film, "MAX_BYTES", 10)
    assert client.put(URL, content=FILM).status_code == 413


def test_only_the_newest_films_are_kept(app, monkeypatch):
    monkeypatch.setattr(run_film_db, "KEEP", 3)
    client = TestClient(app)
    for i in range(5):
        client.put(f"/run-film/r{i}/zh?v=1", content=FILM)
    assert [client.get(f"/run-film/r{i}/zh?v=1").status_code for i in range(5)] == [404, 404, 200, 200, 200]


def test_the_size_guard_lets_a_film_through():
    assert "/maya-sawa/run-film/" in Config.SECURITY_UPLOAD_PATH_PREFIXES and "/run-film/" in Config.SECURITY_UPLOAD_PATH_PREFIXES

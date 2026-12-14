"""Maya's welcome and idle-reminder lines come from the sheet's greetings tab; the JSON file is only the default."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from maya_sawa.api import greetings
from maya_sawa.core.auth.keycloak import require_sheet_editor
from maya_sawa.databases.greeting_db import GreetingDatabase


@pytest.fixture
def client(monkeypatch):
    db = GreetingDatabase(create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                                        poolclass=__import__("sqlalchemy").pool.StaticPool))
    monkeypatch.setattr(greetings, "_database", lambda: db)
    app = FastAPI()
    app.include_router(greetings.router, prefix="/qa")
    app.dependency_overrides[require_sheet_editor] = lambda: {}
    return TestClient(app)


def row(name, kind, chinese, english=""):
    return {"name": name, "kind": kind, "chinese": chinese, "english": english}


def test_file_lines_are_served_until_the_sheet_sends_its_own(client):
    body = client.get("/qa/greetings", params={"name": "Maya", "language": "chinese"}).json()
    assert body["welcome"] and body["saucy"]
    assert "Maya" in client.get("/qa/greetings/names").json()["names"]


def test_sheet_rows_replace_the_file_and_blank_cells_are_skipped(client):
    saved = client.put("/qa/greetings", json={"items": [
        row("Maya", "welcome", "嗨", "Hi"), row("Maya", "saucy", "還在嗎"), row("New", "welcome", "新的"),
        row("", "welcome", "x"), row("Maya", "other", "x")]}).json()
    assert saved["saved"] == 3 and len(saved["rejected"]) == 2
    assert client.get("/qa/greetings", params={"name": "Maya", "language": "english"}).json() == {
        "welcome": ["Hi"], "saucy": []}
    assert client.get("/qa/greetings/names").json()["names"] == ["Maya", "New"]
    assert len(client.get("/qa/greetings/all").json()["items"]) == 3


def test_an_empty_send_does_not_wipe_the_lines(client):
    client.put("/qa/greetings", json={"items": [row("Maya", "welcome", "嗨")]})
    assert client.put("/qa/greetings", json={"items": []}).status_code == 422
    assert client.get("/qa/greetings/names").json()["names"] == ["Maya"]

"""Applications sent, copied from the private ledger into the database, and what they say (2026-12-24)."""
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from maya_sawa.api import linkedin_jobs as api
from maya_sawa.core.auth.keycloak import require_manage_users_request
from maya_sawa.services.job_alerts.applications import ApplicationStore, analyse


def row(**values):
    return {"applied": "2026-12-14", "company": "Example", "role": "Engineer", "channel": "104", "status": "waiting", "note": "",
            "letter": "none", "resume": None, "updated": None, "pitch": "", "gap": "", "letter_text": "", **values}


TODAY = date(2026, 12, 24)


def test_analysis_counts_answers_and_names_what_waits_too_long():
    rows = [row(applied="2026-12-01", company="A", channel="104"), row(applied="2026-12-20", company="B", channel="Workday", letter="saved"),
            row(company="C", channel="Workday", status="progress", letter="saved"), row(company="D", status="closed", letter="lost", resume=False),
            row(company="E", status="withdrawn")]
    result = analyse(rows, TODAY)
    assert result["total"] == 5 and result["byStatus"] == {"waiting": 2, "closed": 1, "progress": 1, "withdrawn": 1}
    assert result["channels"] == [{"channel": "104", "sent": 2, "answered": 1}, {"channel": "Workday", "sent": 2, "answered": 1}]  # E was taken back
    assert result["withLetter"] == {"sent": 2, "answered": 1} and result["withoutLetter"] == {"sent": 2, "answered": 1}
    assert [(item["company"], item["days"]) for item in result["waitingLong"]] == [("A", 23)]
    assert result["letterLost"] == 1 and result["resumeMissing"] == 1


def test_nothing_sent_yet_is_an_empty_analysis_not_an_error():
    assert analyse([], TODAY)["total"] == 0


def test_the_ledger_replaces_what_was_stored_and_keeps_two_roles_at_one_company_apart():
    store = ApplicationStore(create_engine("sqlite://"))
    store.replace([row(), row(role="Lead"), row(company="Old")])
    store.replace([row(status="closed"), row(role="Lead", applied="2026-12-20")])
    assert [(r["role"], r["status"]) for r in store.list()] == [("Lead", "waiting"), ("Engineer", "closed")]


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(api, "applications", lambda: ApplicationStore(engine))
    monkeypatch.setenv("LINKEDIN_APPLY_KEY_SHA256", "2c70e12b7a0646f92279f427c7b38e7334d8e5389cff167a1dc30e73f826b683")  # sha256("key")
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def test_only_the_key_can_write_and_only_the_owner_can_read(client):
    path = "/market/linkedin-jobs/applications"
    assert client.put(path, json={"applications": [row()]}).status_code == 401
    assert client.get(path).status_code in (401, 403)
    assert client.put(path, json={"applications": [row()]}, headers={"X-LinkedIn-Apply-Key": "key"}).json() == {"stored": 1}
    client.app.dependency_overrides[require_manage_users_request] = lambda: {"sub": "owner"}
    answer = client.get(path).json()
    assert answer["applications"][0]["company"] == "Example" and answer["analysis"]["total"] == 1


def test_the_owner_can_read_what_the_letter_said(client):
    path, headers = "/market/linkedin-jobs/applications", {"X-LinkedIn-Apply-Key": "key"}
    sent = row(letter="saved", pitch="主打 API Gateway", gap="沒有 EKS 經驗，直接寫明", letter_text="Dear team,\n\nI build gateways.")
    assert client.put(path, json={"applications": [sent]}, headers=headers).status_code == 200
    assert client.get(path).status_code in (401, 403)
    client.app.dependency_overrides[require_manage_users_request] = lambda: {"sub": "owner"}
    stored = client.get(path).json()["applications"][0]
    assert (stored["pitch"], stored["gap"], stored["letter_text"]) == (sent["pitch"], sent["gap"], sent["letter_text"])


@pytest.mark.parametrize("text", ["Expected: NT$111,111", "TWD 222,222 a year", "年薪 33 萬", "me@example.com", "0912-345-678", "+886 912 345 678"])
@pytest.mark.parametrize("field", ["letter_text", "pitch", "gap", "note"])
def test_pay_and_contact_details_are_refused_even_inside_a_letter(client, field, text):
    body = {"applications": [row(letter="saved", **{field: text})]}
    assert client.put("/market/linkedin-jobs/applications", json=body, headers={"X-LinkedIn-Apply-Key": "key"}).status_code == 422


def test_a_table_made_before_the_letters_gets_their_columns():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ApplicationStore(engine)
    with engine.begin() as connection:
        for name in ("pitch", "gap", "letter_text"):
            connection.execute(text(f"ALTER TABLE maya_job_application DROP COLUMN {name}"))
    store = ApplicationStore(engine)
    store.replace([row(pitch="x")])
    assert store.list()[0]["pitch"] == "x"


def test_unknown_fields_and_an_emptied_ledger_are_refused(client):
    path, headers = "/market/linkedin-jobs/applications", {"X-LinkedIn-Apply-Key": "key"}
    assert client.put(path, json={"applications": [{**row(), "salary": "x"}]}, headers=headers).status_code == 422
    assert client.put(path, json={"applications": []}, headers=headers).status_code == 422
    assert client.put(path, json={"applications": [row(status="maybe")]}, headers=headers).status_code == 422

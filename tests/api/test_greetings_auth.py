"""The sheet's service account may edit greetings; other clients still need the usual audience and role."""
import asyncio

import pytest
from fastapi import HTTPException

from maya_sawa.core.auth import keycloak


@pytest.fixture
def claims(monkeypatch):
    payload = {}

    def fake(token, required_audience=None, any_audience_for=None):
        if payload.get("azp") != any_audience_for and "peoplesystem" not in payload.get("aud", []):
            raise HTTPException(401, "Invalid token audience")
        return dict(payload)

    monkeypatch.setattr(keycloak, "_verify_rs256", fake)
    return payload


def check():
    return asyncio.run(keycloak.require_sheet_editor("Bearer x"))


def test_sheet_service_account_is_accepted(claims):
    claims.update(azp="people-sheet-sync")
    assert check()["azp"] == "people-sheet-sync"


def test_an_admin_is_accepted_and_a_plain_user_is_not(claims):
    claims.update(aud=["peoplesystem"], realm_access={"roles": [keycloak.Config.GIT_COMMIT_REQUIRED_ROLE]})
    assert check()
    claims["realm_access"] = {"roles": []}
    with pytest.raises(HTTPException) as refused:
        check()
    assert refused.value.status_code == 403


def test_the_global_token_check_leaves_greeting_routes_to_their_own_check(monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from maya_sawa.core import security

    def refuse(token):
        raise HTTPException(401, "Invalid token audience")

    monkeypatch.setattr(security, "verify_bearer_token", refuse)
    monkeypatch.setattr(security.SecurityMiddleware, "_rate_limited", lambda *args: False)
    monkeypatch.setattr(security.Config, "SECURITY_ENABLED", True)
    app = FastAPI(root_path="/maya-sawa")
    app.add_middleware(security.SecurityMiddleware)
    for path in ("/qa/greetings", "/qa/greetings/all", "/qa/other"):
        app.add_api_route(path, lambda: {})
    client = TestClient(app)
    header = {"Authorization": "Bearer sheet"}
    for path in ("/maya-sawa/qa/greetings", "/maya-sawa/qa/greetings/all", "/qa/greetings"):
        assert client.get(path, headers=header).status_code == 200, path
    assert client.get("/maya-sawa/qa/other", headers=header).status_code == 401

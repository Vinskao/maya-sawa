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

"""Which endpoints work without signing in is a decision, not an accident (2026-12-25)."""
import inspect
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from maya_sawa.api import qa
from maya_sawa.core import security
from maya_sawa.core.auth import keycloak
from maya_sawa.main import app

BEARER = {"Authorization": "Bearer t"}

OWNER_ONLY = [
    ("GET", "/qa/chat-users", None),
    ("GET", "/qa/chat-stats/someone", None),
    ("DELETE", "/qa/chat-history/someone", None),
    ("GET", "/qa/sync-config", None),
    ("POST", "/qa/stop-sync", None),
    ("POST", "/qa/sync-articles", {}),
    ("POST", "/qa/sync-from-api", {}),
    ("POST", "/qa/sync-people-weapons", {}),
    ("POST", "/qa/convert-to-vector", {"content": "x"}),
    ("POST", "/qa/search-people", {"query": "x"}),
    ("POST", "/voyeur/push/", None),
]

# Writes anybody may send, each with its own protection. Add one only after deciding that it should be public.
OPEN_WRITES = {
    "/line/webhook",                     # signed by LINE
    "/market/ai-visibility/runs",        # inbox with a weekly limit, reviewed before use
    "/market/daily-maya/proposals",      # inbox, reviewed before use
    "/market/watch/weekly/proposals",    # inbox, reviewed before use
    "/market/subscriptions",             # confirmed by mail
    "/market/subscriptions/unsubscribe",
    "/people/get-all",                   # a read that uses POST
    "/qa/query",                         # guests get a "please sign in" answer before any model is called
    "/voyeur/increment/",                # the visitor counter
}
CHECKED = re.compile(r"require_|verify_|authorize|analysis_editor|_member|_owner")


class Chats:
    def get_all_users(self):
        return ["user_1"]

    def get_conversation_stats(self, user_id):
        return {}

    def get_conversation_history(self, user_id, limit=50):
        return [{"user_message": "hi"}]

    def clear_conversation_history(self, user_id):
        return True


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(security.SecurityMiddleware, "_rate_limited", staticmethod(lambda *a: False))
    monkeypatch.setattr(qa, "get_chat_history", lambda: Chats())
    return TestClient(app, raise_server_exceptions=False)


def sign_in(monkeypatch, *roles):
    claims = {"sub": "u1", "preferred_username": "someone", "_roles": list(roles)}
    for module in (keycloak, security):
        monkeypatch.setattr(module, "verify_bearer_token", lambda token: claims)


@pytest.mark.parametrize("method,path,body", OWNER_ONLY)
def test_only_the_owner_may_use_the_maintenance_endpoints(client, monkeypatch, method, path, body):
    assert client.request(method, path, json=body).status_code == 401
    sign_in(monkeypatch, "member")
    assert client.request(method, path, json=body, headers=BEARER).status_code == 403


def test_the_owner_still_manages_chats_and_the_chat_window_still_reads_its_own(client, monkeypatch):
    assert client.get("/qa/chat-history/user_1").json()["total_count"] == 1
    sign_in(monkeypatch, "manage-users")
    assert client.get("/qa/chat-users", headers=BEARER).json()["users"] == ["user_1"]
    assert client.delete("/qa/chat-history/user_1", headers=BEARER).status_code == 200


def test_merging_videos_needs_a_sign_in_before_the_upload_is_read(client, monkeypatch):
    video = {"v1": ("a.mp4", b"x", "video/mp4")}
    for prefix in ("", "/maya-sawa"):
        refused = client.post(f"{prefix}/videos/merge-videos", files=video)
        assert refused.status_code == 401
        assert refused.json()["error"]["code"] == "sign_in_required"     # by the middleware, so the body is never parsed
    sign_in(monkeypatch)
    assert client.post("/videos/merge-videos", headers=BEARER).status_code == 400     # let through: no video was sent


def checks(dependant):
    """The names and the code of everything FastAPI runs before the handler."""
    for sub in dependant.dependencies:
        yield getattr(sub.call, "__name__", "")
        if inspect.isfunction(sub.call):
            yield inspect.getsource(sub.call)
        yield from checks(sub)


def test_every_other_write_checks_who_is_calling():
    unchecked = {route.path for route in app.routes if isinstance(route, APIRoute) and route.methods - {"GET", "HEAD", "OPTIONS"}
                 and not CHECKED.search(" ".join(checks(route.dependant)) + inspect.getsource(route.endpoint))}
    assert unchecked == OPEN_WRITES

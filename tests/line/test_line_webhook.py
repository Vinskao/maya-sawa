import base64
import hashlib
import hmac
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api import line

BODY = json.dumps({"events": [{"type": "follow", "replyToken": "r"}]}).encode()


def sign(body, secret="secret"):
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


@pytest.fixture
def site(monkeypatch):
    handled = []
    monkeypatch.setattr(line.runner, "handle", handled.append)
    monkeypatch.setenv("LINE_CHANNEL_SECRET", "secret")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    app = FastAPI()
    app.include_router(line.router)
    return TestClient(app), handled


def test_only_bodies_signed_by_line_are_answered(site):
    client, handled = site
    post = lambda body, signature: client.post("/line/webhook", content=body, headers={"X-Line-Signature": signature} if signature else {}).status_code
    assert post(BODY, sign(BODY)) == 200 and len(handled) == 1
    assert [post(BODY, None), post(BODY, "簽章".encode().hex()), post(BODY, sign(BODY, "other")), post(BODY + b" ", sign(BODY))] == [401] * 4
    assert len(handled) == 1
    empty = b'{"events":[]}'   # LINE's "Verify" button
    assert post(empty, sign(empty)) == 200 and len(handled) == 1


def test_there_is_no_webhook_before_the_account_exists_and_the_status_is_for_the_owner(site, monkeypatch):
    client, _ = site
    assert client.get("/line/status").status_code in (401, 403)
    monkeypatch.delenv("LINE_CHANNEL_SECRET")
    assert client.post("/line/webhook", content=BODY).status_code == 404


def test_the_deployment_hands_over_both_secrets_without_values():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for name in ("LINE_CHANNEL_SECRET", "LINE_CHANNEL_ACCESS_TOKEN"):
        assert f"'{name}'" in (root / "Jenkinsfile").read_text(encoding="utf-8")
        assert f"key: {name}\n" in (root / "k8s" / "deployment.yaml").read_text(encoding="utf-8").replace("\r\n", "\n")

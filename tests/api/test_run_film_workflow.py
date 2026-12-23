"""2026-12-23: a phone cannot film a long mountain route, so a cloud job stores the films; it proves who it is with GitHub's signature."""
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maya_sawa.api import run_film
from maya_sawa.core.auth import github_actions

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
FILM = b"\x00\x00\x00\x20ftypisomframes"
GOOD = {"iss": github_actions.ISSUER, "aud": "tymultiverse-run-film", "repository": "Vinskao/ty-multiverse", "ref": "refs/heads/dev",
        "workflow_ref": "Vinskao/ty-multiverse/.github/workflows/run-films.yml@refs/heads/dev"}


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def statement(key=KEY, header=None, **changes):
    now = int(time.time())
    parts = [encode(json.dumps(part).encode()) for part in ({"alg": "RS256", "kid": "k1", **(header or {})}, {**GOOD, "nbf": now, "exp": now + 300, **changes})]
    return ".".join([*parts, encode(key.sign(".".join(parts).encode(), padding.PKCS1v15(), hashes.SHA256()))])


@pytest.fixture
def client(monkeypatch):
    numbers = KEY.public_key().public_numbers()
    known = {"k1": {"n": encode(numbers.n.to_bytes(256, "big")), "e": encode(b"\x01\x00\x01")}}
    monkeypatch.setattr(github_actions, "_key", lambda kid: known[kid])
    stored = []

    class Films:
        def save(self, *args):
            stored.append(args[:3])
            return "now"

    async def runs():
        return {"run-1"}
    monkeypatch.setattr(run_film, "films", Films)
    monkeypatch.setattr(run_film, "public_runs", runs)
    app = FastAPI()
    app.include_router(run_film.router)
    client = TestClient(app)
    client.stored = stored
    return client


def put(client, proof):
    return client.put("/run-film/run-1/zh?v=2", content=FILM, headers={"X-GitHub-Statement": proof}).status_code


def test_our_own_workflow_may_store_a_film(client):
    assert put(client, statement()) == 200
    assert client.stored == [("run-1", "zh", "2")]


@pytest.mark.parametrize("proof", [
    lambda: statement(repository="someone/ty-multiverse"),
    lambda: statement(ref="refs/pull/7/merge"),
    lambda: statement(workflow_ref="Vinskao/ty-multiverse/.github/workflows/other.yml@refs/heads/dev"),
    lambda: statement(aud="https://github.com/Vinskao"),
    lambda: statement(iss="https://evil.example"),
    lambda: statement(exp=int(time.time()) - 5),
    lambda: statement(key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    lambda: statement(header={"alg": "none"}),
    lambda: statement(header={"kid": "unknown"}),
    lambda: "not-a-statement",
])
def test_anything_else_is_refused(client, proof):
    assert put(client, proof()) == 403
    assert client.stored == []


def test_no_proof_still_needs_the_owner(client):
    assert client.put("/run-film/run-1/zh?v=2", content=FILM).status_code in (401, 403)

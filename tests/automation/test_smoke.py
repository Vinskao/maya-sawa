"""The smoke check must fail on a wrong status or a broken payload, and pass otherwise."""
import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("smoke", Path(__file__).parents[2] / "scripts" / "smoke.py")
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)

GOOD = json.dumps({"items": [], "asOf": None, "fixed": {}, "automatic": {}, "custom": [], "token_endpoint": "x"}).encode()


def answer(overrides):
    expected = {path: status for _, path, status, _, _ in smoke.CHECKS}
    return lambda path, body: overrides.get(path, (expected[path], GOOD))


def test_all_good():
    assert smoke.run(fetch=answer({}), sleep=lambda _: None) == []


def test_a_wrong_status_and_a_broken_payload_are_reported():
    broken = {"/maya-sawa/healthz": (503, b""), "/maya-sawa/market/dashboard": (200, b"<html>")}
    assert smoke.run(fetch=answer(broken), sleep=lambda _: None) == ["backend health", "quotes"]


def test_deploy_scope_checks_only_this_service():
    seen = []

    def fetch(path, body):
        seen.append(path)
        return answer({})(path, body)

    assert smoke.run(fetch=fetch, sleep=lambda _: None, scope="deploy") == []
    assert "/maya-sawa/healthz" in seen
    # Another service being down must not roll back a good maya-sawa release.
    assert "/" not in seen and "/tymg/auth/user" not in seen
    assert not any(path.startswith("/sso") for path in seen)


def test_the_rollback_drill_forces_a_failure():
    assert smoke.run(fetch=answer({}), sleep=lambda _: None, scope="deploy", force_fail=True) == ["rollback drill"]

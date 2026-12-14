"""The Jenkins deploy job must only continue when GitHub Actions passed the tests for that exact commit."""
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("wait_for_tests", Path(__file__).parents[2] / "scripts" / "wait_for_tests.py")
wait = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wait)


def runs(*items):
    return {"workflow_runs": [{"head_sha": sha, "status": status, "conclusion": result} for sha, status, result in items]}


def test_passes_only_for_a_successful_run_of_this_commit():
    answers = iter([runs(), runs(("abc", "in_progress", None)), runs(("abc", "completed", "success"))])
    assert wait.wait_for("abc", lambda: next(answers), sleep=lambda _: None) is None


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out"])
def test_stops_the_deployment_when_tests_did_not_pass(conclusion):
    with pytest.raises(RuntimeError, match=conclusion):
        wait.wait_for("abc", lambda: runs(("abc", "completed", conclusion)), sleep=lambda _: None)


def test_another_commit_passing_does_not_count_and_waiting_is_bounded():
    clock = iter(range(0, 10_000, 100))
    with pytest.raises(TimeoutError):
        wait.wait_for("abc", lambda: runs(("other", "completed", "success")), sleep=lambda _: None, now=lambda: next(clock), limit=500)

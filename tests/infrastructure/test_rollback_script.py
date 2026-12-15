"""scripts/rollback_previous.sh: remember the running image before a deploy, put it back when the smoke test fails.

kubectl is replaced by a fake that records its arguments, so nothing touches a cluster.
"""
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "rollback_previous.sh"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def run(tmp_path, *args, current_image="ghcr.io/x/app:old", rollout_ok=True):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "kubectl.log"
    fake = bin_dir / "kubectl"
    fake.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        echo "$@" >> "{log.as_posix()}"
        case "$1" in
          get) printf '%s' "{current_image}" ;;
          rollout) {'exit 0' if rollout_ok else 'exit 1'} ;;
        esac
    """))
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir.as_posix()}:{os.environ['PATH']}"}
    result = subprocess.run([BASH, SCRIPT.as_posix(), *args], cwd=tmp_path, env=env, capture_output=True, text=True)
    return result, (log.read_text() if log.exists() else "")


def test_record_saves_the_running_image(tmp_path):
    result, _ = run(tmp_path, "record", "maya-sawa", "maya-sawa", "default")
    assert result.returncode == 0
    assert (tmp_path / ".previous-image-maya-sawa").read_text() == "ghcr.io/x/app:old"


def test_record_without_a_running_deployment_leaves_nothing_to_restore(tmp_path):
    result, _ = run(tmp_path, "record", "maya-sawa", "maya-sawa", "default", current_image="")
    assert result.returncode == 0
    assert not (tmp_path / ".previous-image-maya-sawa").exists() or (tmp_path / ".previous-image-maya-sawa").read_text() == ""


def test_restore_sets_the_old_image_and_waits_for_rollout(tmp_path):
    run(tmp_path, "record", "maya-sawa", "maya-sawa", "default")
    result, log = run(tmp_path, "restore", "maya-sawa", "maya-sawa", "default")
    assert result.returncode == 0
    assert "set image deployment/maya-sawa maya-sawa=ghcr.io/x/app:old -n default" in log
    assert "rollout status deployment/maya-sawa -n default" in log


def test_restore_without_a_recorded_image_fails_loudly(tmp_path):
    result, log = run(tmp_path, "restore", "maya-sawa", "maya-sawa", "default")
    assert result.returncode != 0
    assert "set image" not in log
    assert "no previous image" in (result.stdout + result.stderr).lower()


def test_restore_reports_failure_when_the_old_image_does_not_come_up(tmp_path):
    run(tmp_path, "record", "maya-sawa", "maya-sawa", "default")
    result, _ = run(tmp_path, "restore", "maya-sawa", "maya-sawa", "default", rollout_ok=False)
    assert result.returncode != 0

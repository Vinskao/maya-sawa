"""The website's IB login button starts a local program; nothing from the address may reach it (ibkr-gateway/README.md)."""
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

FOLDER = Path(__file__).resolve().parents[2] / "ibkr-gateway"
BUTTON = (FOLDER / "ib-login-button.cmd").read_text(encoding="ascii")
INSTALL = (FOLDER / "install-button.ps1").read_text(encoding="ascii")


def test_the_program_ignores_whatever_the_address_carries():
    commands = [line for line in BUTTON.splitlines() if not line.lower().startswith("rem")]
    assert not re.search(r"%\*|%[1-9]", "\n".join(commands))
    assert "%1" not in INSTALL and "%*" not in INSTALL


def test_it_is_registered_for_this_user_only():
    assert "HKCU:" in INSTALL and "HKLM" not in INSTALL


def test_no_password_is_asked_for_or_kept():
    assert not re.search(r"password\s*=|SecureString|Get-Credential|Read-Host", BUTTON + INSTALL, re.IGNORECASE)


@pytest.mark.skipif(sys.platform != "win32" or not shutil.which("powershell"), reason="Windows only")
def test_a_dry_run_shows_the_command_and_writes_nothing():
    answer = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(FOLDER / "install-button.ps1"), "-WhatIf"],
                            capture_output=True, text=True, errors="replace", timeout=60)
    assert answer.returncode == 0, answer.stderr
    assert "ib-login-button.cmd" in answer.stdout and "Done." not in answer.stdout

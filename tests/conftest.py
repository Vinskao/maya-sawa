import pytest


class OpenBudget:
    """Room for every request, so a unit test never reads or writes the real count (tests/services/test_gemini_budget.py has the real one)."""

    def spent(self, day):
        return 0

    def take(self, day, micros, cap):
        return True


@pytest.fixture(autouse=True)
def open_gemini_budget(monkeypatch):
    from maya_sawa.services import gemini_budget
    monkeypatch.setattr(gemini_budget, "_db", OpenBudget())

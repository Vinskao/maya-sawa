"""Database modules build their declarative Base without SQLAlchemy's MovedIn20Warning."""

import importlib
import sys
import warnings

import pytest
from sqlalchemy.orm import DeclarativeMeta

MODULES = [
    "maya_sawa.databases.article_db",
    "maya_sawa.databases.conversation_db",
    "maya_sawa.databases.git_commit_db",
    "maya_sawa.databases.portfolio_history_db",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_builds_declarative_base_without_moved_warning(name):
    original = sys.modules.pop(name, None)
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            module = importlib.import_module(name)
    finally:
        # Keep the module other tests already hold so their monkeypatches still apply.
        if original is not None:
            sys.modules[name] = original
    assert isinstance(module.Base, DeclarativeMeta)
    assert module.Base.metadata.tables, f"{name} registered no tables"
    moved = [w for w in caught if "declarative_base" in str(w.message)]
    assert not moved, [str(w.message) for w in moved]

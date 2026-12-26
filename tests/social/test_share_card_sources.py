"""Every source of a data card must be importable: a wrong name only shows up at run time and silently drops the card."""
import ast
import importlib
import inspect

import pytest

from maya_sawa.services import share_card_sources

IMPORTS = [(node.module, node.level, alias.name)
           for node in ast.walk(ast.parse(inspect.getsource(share_card_sources.Sources)))
           if isinstance(node, ast.ImportFrom) for alias in node.names]


@pytest.mark.parametrize("module,level,name", IMPORTS, ids=lambda value: str(value))
def test_what_a_source_imports_exists(module, level, name):
    assert hasattr(importlib.import_module("." * level + module, "maya_sawa.services"), name)

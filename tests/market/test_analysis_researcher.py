"""Every analysis is written by the researcher whose field it is (owner's decision of 2026-12-25, docs/ANALYSIS_RESEARCHERS.md)."""
import inspect
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from maya_sawa.api import market
from maya_sawa.databases.market_ai_analysis_db import public_analysis
from maya_sawa.services.analysis_researcher import OWNERS_FROM, owner_of, researcher_of

ROOT = Path(__file__).resolve().parents[2]
AFTER = OWNERS_FROM + timedelta(hours=1)
ROUTINE = "agent:scheduled-analysis"


@pytest.mark.parametrize("kind, code, who", [
    ("stock", "2330", "uiobbeci"), ("research", "LITE-US", "uiobbeci"), ("peer", "AI-OPTICS", "uiobbeci"),
    ("macro", "US", "chin"), ("macro-node", "REAL-YIELD", "chin"),
    ("macro-node", "FOCUS-LEVERAGE", "maya"),  # margin loans and futures rolls are Maya's field, not macro data
    ("futures", "TXF", "maya"), ("crypto", "BTC", "maya"), ("outlook", "AI", "maya"),
])
def test_the_field_decides_the_researcher(kind, code, who):
    assert owner_of(kind, code) == who


def test_every_kind_of_analysis_the_service_accepts_has_an_owner():
    kinds = re.search(r"product_type not in \{([^}]+)\}", inspect.getsource(market.analysis_target)).group(1)
    for kind in re.findall(r'"([\w-]+)"', kinds):
        assert owner_of(kind, "X") in {"maya", "chin", "uiobbeci"}, kind


def row(**changed):
    return SimpleNamespace(**{"code": "2330", "product_type": "stock", "revision": 3, "model": "Claude", "content": "text",
                              "updated_at": AFTER, "updated_by": ROUTINE, **changed})


def test_the_public_analysis_names_the_researcher():
    assert public_analysis(row())["researcher"] == {"id": "uiobbeci", "name": "Uiobbeci", "role": "產業研究員"}


def test_nobody_is_named_for_older_versions_or_for_text_the_owner_wrote():
    assert public_analysis(row(updated_at=OWNERS_FROM - timedelta(seconds=1)))["researcher"] is None
    assert public_analysis(row(updated_by="some-account"))["researcher"] is None
    assert public_analysis(row(updated_by=None))["researcher"] is None


def test_a_database_time_without_a_zone_is_read_as_utc():
    naive = AFTER.astimezone(timezone.utc).replace(tzinfo=None)
    assert researcher_of("macro", "US", naive, ROUTINE)["id"] == "chin"


def test_a_peer_comparison_keeps_the_researcher():
    from maya_sawa.services.peer_comparison import read_analysis
    content = {"asOf": "2026-12-25", "companies": [{"recordCode": "3081", "name": "聯亞"}, {"recordCode": "4977", "name": "眾達-KY"}],
               "summary": {"zh": "不同", "en": "Different"}, "rows": [], "differences": [], "sources": []}
    saved = public_analysis(row(product_type="peer", code="AI-OPTICS", content=json.dumps(content)))
    assert read_analysis(saved)["researcher"]["id"] == "uiobbeci"


@pytest.mark.parametrize("name, owners", [
    ("market-us-macro-sonnet.md", ("陳子晴", "Uiobbeci", "Maya")), ("market-us-macro-opus.md", ("陳子晴", "Uiobbeci", "Maya")),
    ("market-taiwan-sonnet.md", ("Uiobbeci", "Maya")), ("market-taiwan-opus.md", ("Uiobbeci", "Maya")),
    ("peer-comparison.md", ("Uiobbeci",)),
])
def test_the_routines_write_as_the_researcher_in_charge(name, owners):
    text = (ROOT / "routines" / name).read_text(encoding="utf-8")
    section = text.split("## 由誰負責", 1)[1].split("\n## ", 1)[0]
    assert "config/market-presenters.json" in section and "analysisOwners" in section
    for who in owners:
        assert who in section
    assert "格式" in section and "不署名" in section  # the division changes the angle, not the checked format

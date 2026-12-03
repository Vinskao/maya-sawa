import pytest

from maya_sawa.services.market_reports import validate_claims


def test_confirmed_narrative_requires_prior_reference():
    claim = dict(page=1, segment="foundry", dimension="technology",
                 direction="tailwind", claim="Adoption grew", evidence="Volume rose",
                 narrative_type="existing_confirmation")
    with pytest.raises(ValueError, match="narrative reference"):
        validate_claims([claim], 1)
    claim["narrative_reference"] = "2025 annual report, p. 42"
    assert validate_claims([claim], 1)[0]["narrative_reference"] == claim["narrative_reference"]
    claim["narrative_type"] = "unsupported"
    with pytest.raises(ValueError, match="narrative type"):
        validate_claims([claim], 1)

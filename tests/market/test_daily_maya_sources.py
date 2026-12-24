import pytest

from maya_sawa.services.daily_maya_sources import validate_sources


class Analysis:
    def read(self, kind, code):
        return {'history': [{'revision': 2, 'model': 'Claude Sonnet'}] if (kind, code) == ('stock', '2330') else []}


def test_resolves_real_immutable_revision_and_public_link():
    validate_sources(['stock:2330:2', 'https://example.org/release'], Analysis())


def test_rejects_unknown_revision_and_nonpublic_urls():
    for source in ['stock:2330:3', 'https://localhost/private', 'http://example.org', 'https://127.0.0.1/a']:
        with pytest.raises(ValueError):
            validate_sources([source], Analysis())


def test_the_reason_names_the_source_and_the_accepted_forms():
    """The drafts of 2026-12-21 and 12-23 tried futures:TXF:n and were told only 'Invalid source'."""
    with pytest.raises(ValueError, match='futures:TXF:36') as refused:
        validate_sources(['stock:2330:2', 'futures:TXF:36'], Analysis())
    assert 'stock:' in str(refused.value) and 'https' in str(refused.value)
    with pytest.raises(ValueError, match='stock:2330:3'):
        validate_sources(['stock:2330:3'], Analysis())

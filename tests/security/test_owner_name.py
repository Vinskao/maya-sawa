"""What readers get never carries the owner's real name; Wavo stands in (2026-12-24, skill people-data-privacy).
This repository is public, so the name is only here as hashes."""
import hashlib
import re
from pathlib import Path

from maya_sawa.services import blog_retitle as br

ROOT = Path(__file__).resolve().parents[2]
NAMES = {"b7825e8a22fd94dc": 6, "cd6c6b119598038c": 2}  # hash -> length, letters only
READ_BY_PEOPLE = ("config", "maya_sawa/data", "docs/blog-import", "routines")


def named(text: str) -> list[str]:
    joined = re.sub(r"(?<=[a-z])[-_. ](?=[a-z])", "", text.lower())
    return [joined[max(0, i - 15):i] for i in range(len(joined)) for digest, size in NAMES.items()
            if hashlib.sha256(joined[i:i + size].encode()).hexdigest()[:16] == digest]


def test_feeds_mails_articles_and_routines_do_not_name_the_owner():
    files = [p for folder in READ_BY_PEOPLE for p in (ROOT / folder).rglob("*") if p.suffix in {".json", ".md", ".txt", ".yaml", ".yml"}]
    assert len(files) > 60
    # Hashing every position of long files is slow, so only stretches that begin like a name are looked at.
    starts = re.compile(r'(?<![a-z])t[-_. ]?i|\u5929', re.I)
    found = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for match in starts.finditer(text):
            if named(text[match.start():match.start() + 12]):
                found.append(f"{path.relative_to(ROOT)}:{text.count(chr(10), 0, match.start()) + 1}")
    assert found == []


class Blog:
    def __init__(self, content, published="r1"):
        self.draft, self.published, self.calls = {"title": "T", "content": content}, published, []

    def read(self, slug, admin=False):
        return {"draft": self.draft, "etag": "e1", "published": self.published}

    def save(self, slug, draft, etag, editor):
        self.draft = draft
        self.calls.append("save")
        return {"etag": "e2"}

    def action(self, slug, action, etag, editor):
        self.calls.append((action, etag))


def test_the_certificate_article_calls_the_owner_wavo_once():
    blog = Blog("As part of this certification, somebody built the following projects\n\nAs part of this certification, somebody built more")
    assert br.name_owner("a", blog) == "updated"
    assert blog.draft["content"] == "As part of this certification, Wavo built the following projects\n\nAs part of this certification, Wavo built more"
    assert blog.calls == ["save", ("publish", "e2")]
    assert br.name_owner("a", blog) == "skipped" and len(blog.calls) == 2


def test_an_article_without_that_line_is_left_alone():
    blog = Blog("Nothing about certificates")
    assert br.name_owner("a", blog) == "skipped" and blog.calls == []

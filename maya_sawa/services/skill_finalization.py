"""Explicit skill finalization (2026-12-01): the gate in front of skill articles.

An admin finalizes a skill at a Git commit; only then may its article be published, and only from that commit. Records
live in the blog's PostgreSQL key-value store (`blog/v1/skills/<skill>.json`, versioned like the articles, no DDL).
The payload deliberately has no `published` key: PostgresStore projects any state whose `published` changes into the
search table, and a finalization is not an article."""
import re
from datetime import datetime, timezone

from .blog import Conflict, Missing

SKILL_NAME = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
COMMIT = re.compile(r'^[0-9a-f]{40}$')


class SkillFinalizations:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def _key(skill):
        return f'blog/v1/skills/{skill}.json'

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec='seconds')

    def get(self, skill):
        try:
            return self.store.get(self._key(skill))[0]
        except Missing:
            return None

    def finalize(self, skill, commit, actor):
        """Record (or move) the finalized commit of a skill. The same commit again changes nothing."""
        if not SKILL_NAME.match(skill or ''):
            raise ValueError('Invalid skill name')
        if not COMMIT.match(commit or ''):
            raise ValueError('commit must be a full lowercase 40-character Git SHA')
        try:
            record, etag = self.store.get(self._key(skill))
        except Missing:
            record, etag = None, None
        if record and record['commit'] == commit:
            return record
        record = {**(record or {'publications': []}), 'skill': skill, 'commit': commit,
                  'finalizedAt': self._now(), 'finalizedBy': actor}
        self.store.put(self._key(skill), record, etag)
        return record

    def record_publication(self, skill, commit, slug, revision):
        """Remember which article revision came from which commit (append only)."""
        record, etag = self.store.get(self._key(skill))
        record['publications'] = [*record.get('publications', []),
                                  {'commit': commit, 'slug': slug, 'revision': revision, 'at': self._now()}]
        try:
            self.store.put(self._key(skill), record, etag)
        except Conflict:
            raise
        return record

"""A rollback puts the previous image back, so the database must still work for it.
scripts/check_migrations.py rejects SQL that would break the previous version unless a human marks it reviewed."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("check_migrations", ROOT / "scripts" / "check_migrations.py")
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


def test_additive_changes_pass():
    sql = "CREATE TABLE IF NOT EXISTS t (id INT);\nALTER TABLE t ADD COLUMN IF NOT EXISTS note TEXT;\nCREATE INDEX IF NOT EXISTS i ON t(id);"
    assert check.problems(sql) == []


def test_changes_that_break_the_previous_version_are_flagged():
    for sql in [
        "DROP TABLE t;",
        "ALTER TABLE t DROP COLUMN note;",
        "ALTER TABLE t RENAME COLUMN a TO b;",
        "ALTER TABLE t RENAME TO u;",
        "ALTER TABLE t ALTER COLUMN a TYPE BIGINT;",
        "ALTER TABLE t ADD COLUMN a INT NOT NULL;",
    ]:
        assert check.problems(sql), sql


def test_not_null_with_a_default_is_fine():
    assert check.problems("ALTER TABLE t ADD COLUMN a INT NOT NULL DEFAULT 0;") == []


def test_a_reviewed_marker_allows_a_destructive_change():
    assert check.problems("-- rollback-safe: reviewed 2026-12-15, old code no longer reads it\nDROP TABLE t;") == []


def test_comments_are_not_scanned():
    assert check.problems("-- we will never DROP TABLE here\nCREATE TABLE IF NOT EXISTS t (id INT);") == []


def test_every_migration_in_the_repo_passes():
    for path in sorted((ROOT / "scripts" / "sql").glob("*.sql")):
        assert check.problems(path.read_text(encoding="utf-8")) == [], path.name

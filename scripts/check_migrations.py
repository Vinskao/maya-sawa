"""Reject SQL that would break the previous release, so an automatic rollback still has a working database.

Safe: adding tables, nullable columns, columns with a default, indexes.
Flagged: DROP TABLE/COLUMN, RENAME, ALTER COLUMN TYPE, ADD COLUMN ... NOT NULL without DEFAULT.
A file that really needs one of these carries a `-- rollback-safe: reviewed <date>, <why>` line.
"""
import re
import sys
from pathlib import Path

MARKER = re.compile(r"--\s*rollback-safe:\s*reviewed", re.I)
RULES = [
    (re.compile(r"\bDROP\s+(TABLE|COLUMN|SCHEMA)\b", re.I), "drops something the previous version may still read"),
    (re.compile(r"\bRENAME\b", re.I), "renames something the previous version uses"),
    (re.compile(r"\bALTER\s+COLUMN\b[^;]*\bTYPE\b", re.I), "changes a column type"),
]
NOT_NULL_ADD = re.compile(r"\bADD\s+COLUMN\b[^;,]*\bNOT\s+NULL\b[^;,]*", re.I)


def problems(sql):
    if MARKER.search(sql):
        return []
    code = re.sub(r"--[^\n]*", "", sql)
    found = [message for pattern, message in RULES if pattern.search(code)]
    for match in NOT_NULL_ADD.finditer(code):
        if not re.search(r"\bDEFAULT\b", match.group(0), re.I):
            found.append("adds a NOT NULL column without a default (the previous version cannot insert)")
    return found


if __name__ == "__main__":
    bad = 0
    for path in sorted(Path(sys.argv[1] if len(sys.argv) > 1 else "scripts/sql").glob("*.sql")):
        for message in problems(path.read_text(encoding="utf-8")):
            print(f"{path}: {message}")
            bad += 1
    sys.exit(1 if bad else 0)

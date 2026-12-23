"""Migration 34: store local release notes with each packaged release."""

from __future__ import annotations

V34_STATEMENTS: list[str] = [
    "ALTER TABLE releases ADD COLUMN release_notes TEXT NOT NULL DEFAULT ''",
]

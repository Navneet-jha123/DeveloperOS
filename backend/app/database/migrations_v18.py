"""Migration 18: persist evidence-based spaced-review schedules."""

from __future__ import annotations

V18_STATEMENTS: list[str] = [
    """
    CREATE TABLE learning_review_state (
        skill_id            TEXT PRIMARY KEY REFERENCES learning_skills(id) ON DELETE CASCADE,
        repetitions         INTEGER NOT NULL DEFAULT 0 CHECK (repetitions >= 0),
        interval_days       INTEGER NOT NULL DEFAULT 0 CHECK (interval_days >= 0),
        ease_factor         REAL NOT NULL DEFAULT 2.5 CHECK (ease_factor >= 1.3),
        last_assessment_id  TEXT REFERENCES learning_assessments(id) ON DELETE SET NULL,
        next_due_at         TEXT NOT NULL,
        updated_at          TEXT NOT NULL
    )
    """,
    "ALTER TABLE learning_revisions ADD COLUMN assessment_id TEXT REFERENCES learning_assessments(id) ON DELETE SET NULL",
    "ALTER TABLE learning_revisions ADD COLUMN review_quality INTEGER CHECK (review_quality BETWEEN 0 AND 5)",
    "ALTER TABLE learning_revisions ADD COLUMN interval_days INTEGER CHECK (interval_days > 0)",
    "ALTER TABLE learning_revisions ADD COLUMN ease_factor REAL CHECK (ease_factor >= 1.3)",
    "ALTER TABLE learning_revisions ADD COLUMN repetitions INTEGER CHECK (repetitions >= 0)",
    "CREATE UNIQUE INDEX idx_learning_revisions_assessment ON learning_revisions(assessment_id) WHERE assessment_id IS NOT NULL",
]

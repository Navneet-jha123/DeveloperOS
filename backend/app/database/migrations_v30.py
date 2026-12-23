"""Migration 30: local project-idea intake and review history."""

from __future__ import annotations

V30_STATEMENTS: list[str] = [
    """
    CREATE TABLE project_ideas (
        id                  TEXT PRIMARY KEY,
        project_id          TEXT REFERENCES projects(id) ON DELETE RESTRICT,
        title               TEXT NOT NULL,
        problem_statement   TEXT NOT NULL,
        target_users        TEXT NOT NULL DEFAULT '',
        proposed_solution   TEXT NOT NULL DEFAULT '',
        evidence_notes      TEXT NOT NULL DEFAULT '',
        source_url          TEXT,
        status              TEXT NOT NULL DEFAULT 'CAPTURED'
                            CHECK (status IN ('CAPTURED','REVIEWED','SELECTED','REJECTED','PROMOTED','ARCHIVED')),
        content_revision    INTEGER NOT NULL DEFAULT 1 CHECK (content_revision > 0),
        decision_note       TEXT NOT NULL DEFAULT '',
        decided_by          TEXT,
        decided_at          TEXT,
        created_by          TEXT NOT NULL,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_project_ideas_scope ON project_ideas(project_id,status,updated_at DESC)",
    """
    CREATE TABLE project_idea_reviews (
        id                      TEXT PRIMARY KEY,
        idea_id                 TEXT NOT NULL REFERENCES project_ideas(id) ON DELETE CASCADE,
        revision                INTEGER NOT NULL CHECK (revision > 0),
        idea_revision           INTEGER NOT NULL CHECK (idea_revision > 0),
        problem_clarity         INTEGER NOT NULL CHECK (problem_clarity BETWEEN 0 AND 5),
        user_evidence           INTEGER NOT NULL CHECK (user_evidence BETWEEN 0 AND 5),
        technical_feasibility   INTEGER NOT NULL CHECK (technical_feasibility BETWEEN 0 AND 5),
        resource_fit            INTEGER NOT NULL CHECK (resource_fit BETWEEN 0 AND 5),
        differentiation          INTEGER NOT NULL CHECK (differentiation BETWEEN 0 AND 5),
        rationale               TEXT NOT NULL,
        reviewed_by             TEXT NOT NULL,
        reviewed_at             TEXT NOT NULL,
        UNIQUE(idea_id,revision)
    )
    """,
    "CREATE INDEX idx_project_idea_reviews_latest ON project_idea_reviews(idea_id,revision DESC)",
    "ALTER TABLE project_plans ADD COLUMN source_idea_id TEXT REFERENCES project_ideas(id) ON DELETE SET NULL",
    "CREATE UNIQUE INDEX idx_project_plans_source_idea ON project_plans(source_idea_id) WHERE source_idea_id IS NOT NULL",
]

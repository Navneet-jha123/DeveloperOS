"""Migration 37: persist guided plan requirement answers."""

from __future__ import annotations

V37_STATEMENTS: list[str] = [
    """
    CREATE TABLE project_plan_requirement_answers (
        plan_id       TEXT NOT NULL REFERENCES project_plans(id) ON DELETE CASCADE,
        question_id   TEXT NOT NULL CHECK(question_id IN (
            'problem','users','outcomes','flows','data','integrations',
            'constraints','security','acceptance','out_of_scope'
        )),
        answer        TEXT NOT NULL CHECK(length(answer) BETWEEN 1 AND 4000),
        updated_by    TEXT NOT NULL,
        updated_at    TEXT NOT NULL,
        PRIMARY KEY(plan_id, question_id)
    )
    """,
    "CREATE INDEX idx_plan_requirement_answers_updated ON project_plan_requirement_answers(plan_id, updated_at)",
]

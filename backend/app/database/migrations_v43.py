"""Migration 43: retain curated exercise provenance on learning steps."""

from __future__ import annotations

V43_STATEMENTS: list[str] = [
    "ALTER TABLE learning_steps ADD COLUMN exercise_id TEXT",
    "CREATE UNIQUE INDEX idx_learning_steps_plan_exercise ON learning_steps(plan_id,exercise_id) WHERE exercise_id IS NOT NULL",
]

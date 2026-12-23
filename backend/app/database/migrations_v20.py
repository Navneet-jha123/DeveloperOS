"""Migration 20: link scheduled reminders to saved opportunities."""

V20_STATEMENTS: list[str] = [
    "ALTER TABLE reminders ADD COLUMN opportunity_id TEXT REFERENCES opportunities(id) ON DELETE SET NULL",
    "CREATE INDEX idx_reminders_opportunity ON reminders(opportunity_id, due_at DESC)",
]

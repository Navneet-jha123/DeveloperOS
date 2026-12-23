"""Migration 22: persist workflow dependencies and preserve existing chains."""

V22_STATEMENTS: list[str] = [
    "ALTER TABLE agent_workflow_steps ADD COLUMN depends_on TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(depends_on))",
    "UPDATE agent_workflow_steps SET depends_on=json_array(ordinal - 1) WHERE ordinal > 0",
]

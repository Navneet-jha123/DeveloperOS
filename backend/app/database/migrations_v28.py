"""Migration 28: link creator schedules to local review reminders."""

from __future__ import annotations

V28_STATEMENTS: list[str] = [
    "ALTER TABLE creator_content ADD COLUMN scheduled_reminder_id TEXT REFERENCES reminders(id) ON DELETE SET NULL",
    """
    INSERT INTO reminders(
        id,created_by,title,body,due_at,status,created_at,updated_at
    )
    SELECT
        'rem_creator_' || c.id,
        c.created_by,
        'Review content: ' || substr(c.title,1,184),
        'Review this creator content and publish it manually. No automatic publishing will occur.',
        strftime('%Y-%m-%dT%H:%M:%f+00:00',c.scheduled_at),
        'SCHEDULED',
        strftime('%Y-%m-%dT%H:%M:%f+00:00','now'),
        strftime('%Y-%m-%dT%H:%M:%f+00:00','now')
    FROM creator_content c
    WHERE c.scheduled_at IS NOT NULL
      AND c.status IN ('SCHEDULED','AWAITING_APPROVAL')
      AND c.created_by IN (SELECT id FROM users)
      AND datetime(c.scheduled_at) > datetime('now')
      AND c.scheduled_reminder_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM reminders r WHERE r.id='rem_creator_' || c.id)
    """,
    """
    UPDATE creator_content
    SET scheduled_reminder_id='rem_creator_' || id
    WHERE scheduled_at IS NOT NULL
      AND status IN ('SCHEDULED','AWAITING_APPROVAL')
      AND created_by IN (SELECT id FROM users)
      AND datetime(scheduled_at) > datetime('now')
      AND scheduled_reminder_id IS NULL
      AND EXISTS (SELECT 1 FROM reminders r WHERE r.id='rem_creator_' || creator_content.id)
    """,
    """
    INSERT INTO events(channel,event_type,payload,created_at)
    SELECT
        'reminder','reminder.created',
        '{"reminder_id":"' || r.id || '","due_at":"' || r.due_at || '","opportunity_id":null}',
        r.created_at
    FROM reminders r
    JOIN creator_content c ON r.id='rem_creator_' || c.id
    WHERE c.scheduled_reminder_id=r.id
    """,
    """
    INSERT INTO audit_logs(actor,action,entity_type,entity_id,detail,created_at)
    SELECT
        c.created_by,'reminder.create','reminder',r.id,
        '{"project_id":null,"task_id":null,"opportunity_id":null,"due_at":"' || r.due_at || '"}',
        r.created_at
    FROM reminders r
    JOIN creator_content c ON r.id='rem_creator_' || c.id
    WHERE c.scheduled_reminder_id=r.id
    """,
    "CREATE INDEX idx_creator_content_schedule_reminder ON creator_content(scheduled_reminder_id)",
]

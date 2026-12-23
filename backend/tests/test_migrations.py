"""Migration tests: forward-only application, constraint widening, idempotency."""

from __future__ import annotations

import sqlite3

import pytest

from app.core.config import Settings
from app.core.errors import DatabaseError
from app.database.connection import Database
from app.database.migrations import LATEST_VERSION, apply_migrations
import app.database.migrations as migration_module


@pytest.fixture()
def db(tmp_path) -> Database:
    settings = Settings(runtime_root=tmp_path / "rt", log_to_file=False, _env_file=None)
    database = Database(settings)
    apply_migrations(database)
    return database


class TestMigrations:
    def test_applies_all_migrations(self, db: Database) -> None:
        assert db.schema_version() == LATEST_VERSION
        assert LATEST_VERSION >= 4

    def test_release_notes_migration_preserves_existing_release_rows(self, tmp_path: Path) -> None:
        settings = Settings(
            runtime_root=tmp_path / "release-notes-runtime",
            log_to_file=False,
            _env_file=None,
        )
        database = Database(settings)
        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [item for item in original if item.version <= 33]
            apply_migrations(database)
            database.execute(
                "INSERT INTO releases(id,version,status,started_at,actor) "
                "VALUES('rel_existing','1.0.0','BUILT','2026-01-01T00:00:00Z','owner')"
            )
            migration_module.MIGRATIONS = original
            assert apply_migrations(database) == [34, 35, 36, 37, 38, 39, 40, 41, 42, 43]
            row = database.fetch_one(
                "SELECT version,release_notes FROM releases WHERE id='rel_existing'"
            )
            assert tuple(row) == ("1.0.0", "")
        finally:
            migration_module.MIGRATIONS = original

    def test_task_model_policy_migration_adds_profile_storage(self, db: Database) -> None:
        execution_columns = {row["name"] for row in db.fetch_all("PRAGMA table_info(executions)")}
        assert "model_task_type" in execution_columns
        columns = {row["name"] for row in db.fetch_all("PRAGMA table_info(model_task_policies)")}
        assert {
            "task_type", "preferred_provider_id", "preferred_model_id",
            "fallback_provider_id", "fallback_model_id", "updated_by", "updated_at",
        } <= columns
        indexes = {row["name"] for row in db.fetch_all("PRAGMA index_list(model_task_policies)")}
        assert "idx_model_task_policies_updated" in indexes
        workflow_columns = {row["name"] for row in db.fetch_all("PRAGMA table_info(agent_workflow_steps)")}
        assert {"model_task_type", "memory_ids", "document_ids", "auto_context"} <= workflow_columns
        with pytest.raises(DatabaseError):
            db.execute(
                "INSERT INTO model_task_policies(task_type,preferred_provider_id,preferred_model_id,"
                "fallback_provider_id,updated_by,updated_at) VALUES('coding','fake','model','backup','owner','now')"
            )

    def test_agent_workflow_model_task_migration_is_additive(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-workflow-model-task", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 32]
            apply_migrations(database)
            before = {row["name"] for row in database.fetch_all("PRAGMA table_info(agent_workflow_steps)")}
            assert "model_task_type" not in before
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == [33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43]
        after = {row["name"] for row in database.fetch_all("PRAGMA table_info(agent_workflow_steps)")}
        assert "model_task_type" in after

    def test_reapplication_is_a_no_op(self, db: Database) -> None:
        assert apply_migrations(db) == []
        assert db.schema_version() == LATEST_VERSION

    def test_expected_tables_exist(self, db: Database) -> None:
        tables = {
            row["name"]
            for row in db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        required = {
            "users",
            "devices",
            "auth_sessions",
            "pairing_codes",
            "executions",
            "events",
            "backups",
            "settings",
            "approvals",
            "tasks",
            "projects",
            "quality_runs",
            "releases",
            "opportunities",
            "creator_accounts",
            "creator_content",
            "creator_metric_snapshots",
            "learning_revisions",
            "learning_assessments",
            "learning_review_state",
            "agent_workflows",
            "agent_workflow_steps",
            "agent_workflow_attempts",
            "notifications",
            "reminders",
            "system_error_acknowledgements",
            "project_documents",
            "project_code_files",
            "project_code_symbols",
            "project_ideas",
            "project_idea_reviews",
            "opencode_usage_snapshots",
            "project_plan_requirement_answers",
            "system_resource_thresholds",
            "opencode_session_archives",
            "release_build_targets",
        }
        assert required <= tables

    def test_guided_plan_requirement_answers_are_scoped_and_bounded(self, db: Database) -> None:
        db.execute(
            "INSERT INTO projects(id,key,name,created_at,updated_at) VALUES('p_req','p_req','Requirements','now','now')"
        )
        db.execute(
            "INSERT INTO project_plans(id,project_id,title,objective,created_by,created_at,updated_at) "
            "VALUES('plan_req','p_req','Requirements','Capture needs','owner','now','now')"
        )
        db.execute(
            "INSERT INTO project_plan_requirement_answers(plan_id,question_id,answer,updated_by,updated_at) "
            "VALUES('plan_req','problem','Solve a user problem','owner','now')"
        )
        row = db.fetch_one(
            "SELECT question_id,answer FROM project_plan_requirement_answers WHERE plan_id='plan_req'"
        )
        assert tuple(row) == ("problem", "Solve a user problem")
        with pytest.raises(DatabaseError):
            db.execute(
                "INSERT INTO project_plan_requirement_answers(plan_id,question_id,answer,updated_by,updated_at) "
                "VALUES('plan_req','unknown','answer','owner','now')"
            )

    def test_module_seed_is_present(self, db: Database) -> None:
        row = db.fetch_one("SELECT COUNT(*) AS n FROM modules")
        assert int(row["n"]) == 12

    def test_integrity_ok(self, db: Database) -> None:
        assert db.integrity_check() == "ok"

    def test_task_deadline_migration_adds_nullable_column_and_index(self, db: Database) -> None:
        columns = {row["name"] for row in db.fetch_all("PRAGMA table_info(tasks)")}
        indexes = {row["name"] for row in db.fetch_all("PRAGMA index_list(tasks)")}
        assert "due_at" in columns
        assert "idx_tasks_due_at" in indexes

    def test_opportunity_reminder_migration_adds_link_and_index(self, db: Database) -> None:
        columns = {row["name"] for row in db.fetch_all("PRAGMA table_info(reminders)")}
        indexes = {row["name"] for row in db.fetch_all("PRAGMA index_list(reminders)")}
        assert "opportunity_id" in columns
        assert "idx_reminders_opportunity" in indexes

    def test_task_notification_category_is_allowed(self, db: Database) -> None:
        schema = db.fetch_one("SELECT sql FROM sqlite_master WHERE type='table' AND name='notifications'")
        assert schema is not None
        assert "'task'" in schema["sql"]
        assert "'system'" in schema["sql"]

    def test_resource_threshold_migration_preserves_inbox_rows_and_foreign_keys(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-resource-thresholds", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module
        from app.services.events import EventService

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [m for m in original if m.version <= 37]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        seq = EventService(database).emit(
            channel="system", event_type="migration.preserved", payload={}
        )
        database.execute(
            "INSERT INTO notifications(id,event_seq,category,tone,title,body,source_type,source_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            ("ntf_before_resource_alerts", seq, "task", "warn", "Existing", "Existing row", "task", "tsk_existing", "now"),
        )

        assert apply_migrations(database) == [38, 39, 40, 41, 42, 43]
        row = database.fetch_one(
            "SELECT category,title FROM notifications WHERE id='ntf_before_resource_alerts'"
        )
        assert tuple(row) == ("task", "Existing")
        threshold_schema = database.fetch_one(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='system_resource_thresholds'"
        )
        assert threshold_schema is not None
        assert database.fetch_all("PRAGMA foreign_key_check") == []

    def test_agent_workflow_dependency_migration_adds_json_column(self, db: Database) -> None:
        columns = {row["name"]: row for row in db.fetch_all("PRAGMA table_info(agent_workflow_steps)")}
        dependency_column = columns["depends_on"]
        assert dependency_column["notnull"] == 1
        assert dependency_column["dflt_value"] == "'[]'"

        db.execute(
            "INSERT INTO projects(id,key,name,created_at,updated_at) VALUES('p_dag','p_dag','DAG','now','now')"
        )
        db.execute(
            "INSERT INTO agent_workflows(id,project_id,title,workspace_path,created_by,created_at,updated_at) "
            "VALUES('awf_dag','p_dag','DAG','C:/workspace','usr_owner','now','now')"
        )
        db.execute(
            "INSERT INTO agent_workflow_steps(id,workflow_id,ordinal,title,prompt,agent,created_at,updated_at) "
            "VALUES('aws_legacy','awf_dag',0,'Legacy','prompt','plan','now','now')"
        )
        legacy = db.fetch_one("SELECT depends_on FROM agent_workflow_steps WHERE id='aws_legacy'")
        assert legacy["depends_on"] == "[]"

        with pytest.raises(DatabaseError, match="json_valid"):
            db.execute(
                "INSERT INTO agent_workflow_steps(id,workflow_id,ordinal,title,prompt,agent,depends_on,created_at,updated_at) "
                "VALUES('aws_invalid_json','awf_dag',1,'Bad','prompt','plan','{','now','now')"
            )

    def test_agent_workflow_dependency_migration_preserves_existing_chain(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-workflow-chain", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version < 22]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        database.execute(
            "INSERT INTO projects(id,key,name,created_at,updated_at) VALUES('p_legacy','p_legacy','Legacy','now','now')"
        )
        database.execute(
            "INSERT INTO agent_workflows(id,project_id,title,workspace_path,created_by,created_at,updated_at) "
            "VALUES('awf_legacy','p_legacy','Legacy','C:/workspace','usr_owner','now','now')"
        )
        for ordinal in range(3):
            database.execute(
                "INSERT INTO agent_workflow_steps(id,workflow_id,ordinal,title,prompt,agent,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (f"aws_legacy_{ordinal}", "awf_legacy", ordinal, f"Step {ordinal}", "prompt", "plan", "now", "now"),
            )

        assert apply_migrations(database) == list(range(22, LATEST_VERSION + 1))
        steps = database.fetch_all(
            "SELECT depends_on FROM agent_workflow_steps WHERE workflow_id='awf_legacy' ORDER BY ordinal"
        )
        assert [row["depends_on"] for row in steps] == ["[]", "[0]", "[1]"]
        assert database.integrity_check() == "ok"

    def test_document_index_migration_adds_project_scoped_storage(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-document-index", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 22]
            apply_migrations(database)
            assert database.fetch_one(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='project_documents'"
            ) is None
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 23]
            assert apply_migrations(database) == [23]
        finally:
            migration_module.MIGRATIONS = original

        columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(project_documents)")}
        assert {"project_id", "workspace_path", "relative_path", "content", "sha256"} <= columns
        foreign_keys = database.fetch_all("PRAGMA foreign_key_list(project_documents)")
        assert any(row["table"] == "projects" and row["from"] == "project_id" for row in foreign_keys)
        indexes = database.fetch_all("PRAGMA index_list(project_documents)")
        assert any(row["name"] == "idx_project_documents_project" for row in indexes)
        assert database.fetch_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='project_documents_fts'"
        ) is None

        now = "2026-01-01T00:00:00.000+00:00"
        database.execute(
            "INSERT INTO projects(id,key,name,created_at,updated_at) VALUES(?,?,?,?,?)",
            ("project_fts", "project_fts", "FTS project", now, now),
        )
        database.execute(
            "INSERT INTO project_documents(id,project_id,workspace_path,relative_path,title,content,sha256,byte_count,indexed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            ("doc_legacy", "project_fts", "C:/workspace", "docs/legacy.md", "Legacy", "Legacy recovery documentation.", "a" * 64, 31, now),
        )

        assert apply_migrations(database) == list(range(24, LATEST_VERSION + 1))
        assert database.fetch_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='project_documents_fts'"
        ) is not None
        legacy_match = database.fetch_all(
            "SELECT d.id FROM project_documents_fts JOIN project_documents d "
            "ON d.rowid=project_documents_fts.rowid "
            "WHERE project_documents_fts MATCH ? AND d.project_id=?",
            ('content : "legacy recovery"', "project_fts"),
        )
        assert [row["id"] for row in legacy_match] == ["doc_legacy"]

        database.execute(
            "UPDATE project_documents SET content='Updated recovery guide.' WHERE id='doc_legacy'"
        )
        assert database.fetch_one(
            "SELECT rowid FROM project_documents_fts WHERE project_documents_fts MATCH ?",
            ('content : "legacy recovery"',),
        ) is None
        assert database.fetch_one(
            "SELECT rowid FROM project_documents_fts WHERE project_documents_fts MATCH ?",
            ('content : "updated recovery"',),
        ) is not None
        database.execute("DELETE FROM project_documents WHERE id='doc_legacy'")
        assert database.fetch_one(
            "SELECT rowid FROM project_documents_fts WHERE project_documents_fts MATCH ?",
            ('content : "updated recovery"',),
        ) is None

    def test_memory_history_migration_backfills_baseline_and_enforces_append_only(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-memory-history", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 24]
            apply_migrations(database)
            now = "2026-01-01T00:00:00.000+00:00"
            database.execute(
                "INSERT INTO projects(id,key,name,created_at,updated_at) VALUES(?,?,?,?,?)",
                ("project_memory", "project_memory", "Memory project", now, now),
            )
            database.execute(
                "INSERT INTO project_memory(id,project_id,kind,title,content,tags,created_by,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                ("mem_legacy", "project_memory", "DECISION", "Legacy decision", "Baseline content", "[]", "owner_1", now, now),
            )
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == list(range(25, LATEST_VERSION + 1))
        baseline = database.fetch_one(
            "SELECT revision,change_type,kind,title,content,actor FROM project_memory_revisions WHERE memory_id=?",
            ("mem_legacy",),
        )
        assert tuple(baseline) == (1, "BASELINE", "DECISION", "Legacy decision", "Baseline content", "owner_1")
        with pytest.raises(DatabaseError):
            database.execute("UPDATE project_memory_revisions SET content='rewritten' WHERE memory_id='mem_legacy'")
        with pytest.raises(DatabaseError):
            database.execute("DELETE FROM project_memory_revisions WHERE memory_id='mem_legacy'")

    def test_calendar_migration_adds_project_scoped_scheduling(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-calendar", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 25]
            apply_migrations(database)
            assert database.fetch_one(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='calendar_events'"
            ) is None
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == list(range(26, LATEST_VERSION + 1))
        columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(calendar_events)")}
        assert {"project_id", "title", "starts_at", "ends_at", "timezone_name", "status"} <= columns
        foreign_keys = database.fetch_all("PRAGMA foreign_key_list(calendar_events)")
        assert any(row["table"] == "projects" and row["from"] == "project_id" for row in foreign_keys)
        indexes = {row["name"] for row in database.fetch_all("PRAGMA index_list(calendar_events)")}
        assert {"idx_calendar_events_time", "idx_calendar_events_project"} <= indexes

    def test_resource_history_migration_adds_bounded_sample_storage(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-resource-history", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 26]
            apply_migrations(database)
            assert database.fetch_one(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='system_resource_samples'"
            ) is None
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == list(range(27, LATEST_VERSION + 1))
        creator_columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(creator_content)")}
        assert "scheduled_reminder_id" in creator_columns
        creator_foreign_keys = database.fetch_all("PRAGMA foreign_key_list(creator_content)")
        assert any(row["table"] == "reminders" and row["from"] == "scheduled_reminder_id" for row in creator_foreign_keys)
        columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(system_resource_samples)")}
        assert {"sampled_at", "actor", "memory_used_percent", "disk_used_percent", "database_bytes"} <= columns
        indexes = {row["name"] for row in database.fetch_all("PRAGMA index_list(system_resource_samples)")}
        assert "idx_system_resource_samples_time" in indexes

    def test_creator_schedule_migration_backfills_only_future_review_reminders(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-creator-schedules", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [migration for migration in original if migration.version <= 27]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        now = "2026-12-12T00:00:00.000+00:00"
        database.execute(
            "INSERT INTO users(id,username,password_hash,created_at,updated_at) VALUES(?,?,?,?,?)",
            ("owner_legacy", "legacy-owner", "not-a-real-password-hash", now, now),
        )
        database.execute(
            "INSERT INTO creator_accounts(id,platform,display_name,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            ("acct_legacy", "OTHER", "Legacy account", "owner_legacy", now, now),
        )
        database.execute(
            "INSERT INTO creator_content(id,account_id,title,body,scheduled_at,status,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,'SCHEDULED',?,?,?)",
            ("content_legacy", "acct_legacy", "Legacy planned post", "Do not copy the body", "2099-03-10T18:00:00+05:30", "owner_legacy", now, now),
        )
        database.execute(
            "INSERT INTO creator_content(id,account_id,title,body,scheduled_at,status,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,'SCHEDULED',?,?,?)",
            ("content_past", "acct_legacy", "Old plan", "Old body", "2020-03-10T18:00:00+05:30", "owner_legacy", now, now),
        )

        assert apply_migrations(database) == list(range(28, LATEST_VERSION + 1))
        content = database.fetch_one("SELECT scheduled_reminder_id FROM creator_content WHERE id='content_legacy'")
        assert content["scheduled_reminder_id"] == "rem_creator_content_legacy"
        reminder = database.fetch_one("SELECT * FROM reminders WHERE id=?", (content["scheduled_reminder_id"],))
        assert reminder["status"] == "SCHEDULED"
        assert reminder["due_at"] == "2099-03-10T12:30:00.000+00:00"
        assert "No automatic publishing" in reminder["body"]
        assert "Do not copy the body" not in reminder["body"]
        assert database.fetch_one("SELECT scheduled_reminder_id FROM creator_content WHERE id='content_past'")["scheduled_reminder_id"] is None
        assert database.fetch_one(
            "SELECT COUNT(*) AS n FROM events WHERE event_type='reminder.created' AND payload LIKE ?",
            (f"%{content['scheduled_reminder_id']}%",),
        )["n"] == 1
        assert database.fetch_one(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE action='reminder.create' AND entity_id=?",
            (content["scheduled_reminder_id"],),
        )["n"] == 1

    def test_code_index_migration_creates_project_scoped_symbol_storage(self, db: Database) -> None:
        files = {row["name"] for row in db.fetch_all("PRAGMA table_info(project_code_files)")}
        symbols = {row["name"] for row in db.fetch_all("PRAGMA table_info(project_code_symbols)")}
        assert {"project_id", "workspace_path", "relative_path", "language", "sha256", "is_current"} <= files
        assert {"code_file_id", "ordinal", "name", "kind", "line"} <= symbols
        file_foreign_keys = db.fetch_all("PRAGMA foreign_key_list(project_code_files)")
        symbol_foreign_keys = db.fetch_all("PRAGMA foreign_key_list(project_code_symbols)")
        assert any(row["table"] == "projects" and row["from"] == "project_id" for row in file_foreign_keys)
        assert any(row["table"] == "project_code_files" and row["from"] == "code_file_id" for row in symbol_foreign_keys)
        assert db.integrity_check() == "ok"

    def test_code_index_language_migration_preserves_files_symbols_and_cascades(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-code-index-languages", log_to_file=False, _env_file=None)
        database = Database(settings)
        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [item for item in original if item.version <= 40]
            apply_migrations(database)
            database.execute(
                "INSERT INTO projects(id,key,name,created_at,updated_at) VALUES('p_code41','p_code41','Code','now','now')"
            )
            database.execute(
                "INSERT INTO project_code_files(id,project_id,workspace_path,relative_path,language,sha256,byte_count,indexed_at) "
                "VALUES('file_code41','p_code41','C:/work','src/legacy.ts','typescript',?,12,'now')",
                ("a" * 64,),
            )
            database.execute(
                "INSERT INTO project_code_symbols(id,code_file_id,ordinal,name,kind,line) "
                "VALUES('symbol_code41','file_code41',0,'Legacy','class',3)"
            )
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == [41, 42, 43]
        file_row = database.fetch_one(
            "SELECT project_id,relative_path,language,sha256,byte_count FROM project_code_files WHERE id='file_code41'"
        )
        assert tuple(file_row) == ("p_code41", "src/legacy.ts", "typescript", "a" * 64, 12)
        symbol_row = database.fetch_one(
            "SELECT code_file_id,name,kind,line FROM project_code_symbols WHERE id='symbol_code41'"
        )
        assert tuple(symbol_row) == ("file_code41", "Legacy", "class", 3)

        for index, language in enumerate(("go", "rust", "java", "csharp")):
            database.execute(
                "INSERT INTO project_code_files(id,project_id,workspace_path,relative_path,language,sha256,byte_count,indexed_at) "
                "VALUES(?,?,?,?,?,?,0,'now')",
                (f"file_new_{index}", "p_code41", "C:/work", f"src/new_{index}", language, "b" * 64),
            )
        with pytest.raises(DatabaseError):
            database.execute(
                "INSERT INTO project_code_files(id,project_id,workspace_path,relative_path,language,sha256,byte_count,indexed_at) "
                "VALUES('file_invalid','p_code41','C:/work','invalid.xyz','unknown','c',0,'now')"
            )

        assert database.fetch_all("PRAGMA foreign_key_check") == []
        database.execute("DELETE FROM project_code_files WHERE id='file_code41'")
        assert database.fetch_one(
            "SELECT id FROM project_code_symbols WHERE id='symbol_code41'"
        ) is None

    def test_creator_metrics_migration_is_additive_and_constrained(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-creator-metrics", log_to_file=False, _env_file=None)
        database = Database(settings)
        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [item for item in original if item.version <= 41]
            apply_migrations(database)
            assert database.fetch_one(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='creator_metric_snapshots'"
            ) is None
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == [42, 43]
        columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(creator_metric_snapshots)")}
        assert {
            "account_id", "content_id", "observed_at", "followers", "impressions", "views",
            "likes", "comments", "shares", "clicks", "notes", "created_by", "created_at",
        } <= columns
        assert {row["table"] for row in database.fetch_all("PRAGMA foreign_key_list(creator_metric_snapshots)")} == {
            "creator_accounts", "creator_content",
        }

    def test_idea_migration_adds_review_history_and_plan_link(self, db: Database) -> None:
        ideas = {row["name"] for row in db.fetch_all("PRAGMA table_info(project_ideas)")}
        reviews = {row["name"] for row in db.fetch_all("PRAGMA table_info(project_idea_reviews)")}
        plans = {row["name"] for row in db.fetch_all("PRAGMA table_info(project_plans)")}
        assert {"project_id", "status", "content_revision", "source_url"} <= ideas
        assert {"idea_revision", "technical_feasibility", "rationale"} <= reviews
        assert "source_idea_id" in plans
        assert any(row["table"] == "project_ideas" for row in db.fetch_all("PRAGMA foreign_key_list(project_plans)"))
        assert db.integrity_check() == "ok"

    def test_learning_exercise_migration_is_additive_and_idempotent(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-learning-exercise", log_to_file=False, _env_file=None)
        database = Database(settings)
        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [item for item in original if item.version <= 42]
            apply_migrations(database)
            before = {row["name"] for row in database.fetch_all("PRAGMA table_info(learning_steps)")}
            assert "exercise_id" not in before
            database.execute(
                "INSERT INTO learning_plans(id,title,objective,created_by,created_at,updated_at) "
                "VALUES('plan_before_exercise_migration','Existing plan','Keep existing rows','owner','now','now')"
            )
            database.execute(
                "INSERT INTO learning_steps(id,plan_id,title,created_at,updated_at) "
                "VALUES('step_before_exercise_migration','plan_before_exercise_migration','Existing step','now','now')"
            )
        finally:
            migration_module.MIGRATIONS = original

        assert apply_migrations(database) == [43]
        columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(learning_steps)")}
        assert "exercise_id" in columns
        indexes = {row["name"] for row in database.fetch_all("PRAGMA index_list(learning_steps)")}
        assert "idx_learning_steps_plan_exercise" in indexes
        preserved = database.fetch_one(
            "SELECT title,exercise_id FROM learning_steps WHERE id='step_before_exercise_migration'"
        )
        assert tuple(preserved) == ("Existing step", None)
        assert apply_migrations(database) == []
        assert database.integrity_check() == "ok"

    def test_opencode_usage_migration_adds_bounded_numeric_snapshot_storage(self, db: Database) -> None:
        columns = {row["name"] for row in db.fetch_all("PRAGMA table_info(opencode_usage_snapshots)")}
        assert {
            "session_id", "model_provider", "model_id", "input_tokens", "output_tokens",
            "reasoning_tokens", "cache_read_tokens", "cache_write_tokens", "reported_cost_usd",
            "usage_available", "observed_at",
        } <= columns
        indexes = {row["name"] for row in db.fetch_all("PRAGMA index_list(opencode_usage_snapshots)")}
        assert "idx_opencode_usage_observed" in indexes
        assert db.integrity_check() == "ok"

class TestConstraintWidening:
    """Migration 4 must let the execution lifecycle statuses be stored.

    Before migration 4 the CHECK list in migration 1 rejected DISPATCHED, so
    this test would fail with an opaque IntegrityError at dispatch time.
    """

    def _project(self, db: Database) -> None:
        db.execute(
            "INSERT INTO projects (id, key, name, description, status, tags, metadata, "
            "created_at, updated_at) VALUES ('p1', 'p1', 'P', '', 'ACTIVE', '[]', '{}', "
            "'2020-01-01T00:00:00.000+00:00', '2020-01-01T00:00:00.000+00:00')"
        )

    @pytest.mark.parametrize(
        "status", ["DISPATCHED", "WAITING_FOR_DEVICE", "RUNNING", "INTERRUPTED"]
    )
    def test_task_accepts_execution_statuses(self, db: Database, status: str) -> None:
        self._project(db)
        db.execute(
            "INSERT INTO tasks (id, project_id, title, description, priority, status, "
            "attempts, result, metadata, created_at, updated_at) VALUES "
            "(?, 'p1', 'T', '', 'MEDIUM', ?, 0, '{}', '{}', '2020', '2020')",
            (f"t-{status}", status),
        )
        row = db.fetch_one("SELECT status FROM tasks WHERE id = ?", (f"t-{status}",))
        assert row["status"] == status

    def test_approval_accepts_cancelled(self, db: Database) -> None:
        db.execute(
            "INSERT INTO approvals (id, action, status, requested_by, reason, payload, "
            "created_at, updated_at, parameters) VALUES "
            "('a1', 'x', 'CANCELLED', 's', '', '{}', '2020', '2020', '{}')"
        )
        assert db.fetch_one("SELECT status FROM approvals WHERE id = 'a1'")["status"] == "CANCELLED"

    def test_rebuild_preserved_existing_rows(self, tmp_path) -> None:
        """Rows written before the rebuild must survive it unchanged."""
        settings = Settings(runtime_root=tmp_path / "rt2", log_to_file=False, _env_file=None)
        database = Database(settings)

        # Apply only migrations 1-3 to simulate an existing installation.
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [m for m in original if m.version <= 3]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        assert database.schema_version() == 3
        database.execute(
            "INSERT INTO projects (id, key, name, description, status, tags, metadata, "
            "created_at, updated_at) VALUES ('pX', 'pX', 'Legacy', '', 'ACTIVE', '[]', '{}', "
            "'2020', '2020')"
        )
        database.execute(
            "INSERT INTO tasks (id, project_id, title, description, priority, status, "
            "attempts, result, metadata, created_at, updated_at) VALUES "
            "('tX', 'pX', 'Kept', '', 'MEDIUM', 'RUNNING', 0, '{}', '{}', '2020', '2020')"
        )

        applied = apply_migrations(database)
        assert applied == list(range(4, LATEST_VERSION + 1))
        assert database.schema_version() == LATEST_VERSION

        row = database.fetch_one("SELECT title, status FROM tasks WHERE id = 'tX'")
        assert row["title"] == "Kept"
        assert row["status"] == "RUNNING"
        assert database.fetch_one(
            "SELECT name FROM projects WHERE id = 'pX'"
        )["name"] == "Legacy"
        assert database.integrity_check() == "ok"
        assert database.fetch_all("PRAGMA foreign_key_check") == []

    def test_reminder_migration_preserves_existing_inbox_rows(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-notice", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [m for m in original if m.version <= 13]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        database.execute(
            "INSERT INTO events(channel,event_type,payload,created_at) VALUES('execution','execution.failed','{}','2025-01-01T00:00:00+00:00')"
        )
        event_seq = int(database.fetch_one("SELECT MAX(seq) AS seq FROM events")["seq"])
        database.execute(
            "INSERT INTO notifications(id,event_seq,category,tone,title,body,source_type,source_id,created_at) "
            "VALUES('ntf_preserved',?,'execution','danger','Kept','Existing notice','execution','exc_old','2025-01-01T00:00:00+00:00')",
            (event_seq,),
        )

        assert apply_migrations(database) == list(range(14, LATEST_VERSION + 1))
        row = database.fetch_one("SELECT category,title,body FROM notifications WHERE id='ntf_preserved'")
        assert tuple(row) == ("execution", "Kept", "Existing notice")
        assert database.fetch_all("PRAGMA foreign_key_check") == []

    def test_learning_revision_reminder_link_migration_preserves_rows(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-learning-reminder", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [m for m in original if m.version <= 14]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        database.execute(
            "INSERT INTO projects(id,key,name,description,status,tags,metadata,created_at,updated_at) "
            "VALUES('p-learning','p-learning','Learning','','ACTIVE','[]','{}','2025','2025')"
        )
        database.execute(
            "INSERT INTO learning_skills(id,project_id,name,level,notes,created_at,updated_at) "
            "VALUES('skill-1','p-learning','Python',1,'','2025','2025')"
        )
        database.execute(
            "INSERT INTO learning_revisions(id,skill_id,title,due_at,status,notes,created_at,updated_at) "
            "VALUES('revision-1','skill-1','Review','2030-02-03','SCHEDULED','','2025','2025')"
        )

        assert apply_migrations(database) == list(range(15, LATEST_VERSION + 1))
        row = database.fetch_one(
            "SELECT id,reminder_id,assessment_id,review_quality,interval_days,ease_factor,repetitions "
            "FROM learning_revisions WHERE id='revision-1'"
        )
        assert tuple(row) == ("revision-1", None, None, None, None, None, None)
        assert database.fetch_one("SELECT * FROM learning_review_state") is None
        assert database.fetch_all("PRAGMA foreign_key_check") == []

    def test_recovery_ack_migration_binds_existing_ack_to_current_failure(self, tmp_path) -> None:
        settings = Settings(runtime_root=tmp_path / "rt-recovery-ack", log_to_file=False, _env_file=None)
        database = Database(settings)
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        try:
            migration_module.MIGRATIONS = [m for m in original if m.version <= 16]
            apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        database.execute(
            "INSERT INTO users(id,username,password_hash,created_at,updated_at) "
            "VALUES('usr_recovery','owner','test-hash','2025-01-01','2025-01-01')"
        )
        database.execute(
            "INSERT INTO projects(id,key,name,description,status,tags,metadata,created_at,updated_at) "
            "VALUES('p-recovery','p-recovery','Recovery','','ACTIVE','[]','{}','2025','2025')"
        )
        failure_at = "2025-01-02T03:04:05.000+00:00"
        database.execute(
            "INSERT INTO tasks(id,project_id,title,status,attempts,result,metadata,created_at,updated_at) "
            "VALUES('tsk_recovery','p-recovery','Retry me','INTERRUPTED',0,'{}','{}',?,?)",
            ("2025-01-01T00:00:00.000+00:00", failure_at),
        )
        database.execute(
            "INSERT INTO system_error_acknowledgements(source_kind,source_id,acknowledged_by,acknowledged_at) "
            "VALUES('task','tsk_recovery','usr_recovery','2025-01-02T03:05:00.000+00:00')"
        )
        later_failure_at = "2025-01-02T03:06:00.000+00:00"
        database.execute(
            "INSERT INTO tasks(id,project_id,title,status,attempts,result,metadata,created_at,updated_at) "
            "VALUES('tsk_retried','p-recovery','Retried','INTERRUPTED',1,'{}','{}',?,?)",
            ("2025-01-01T00:00:00.000+00:00", later_failure_at),
        )
        database.execute(
            "INSERT INTO system_error_acknowledgements(source_kind,source_id,acknowledged_by,acknowledged_at) "
            "VALUES('task','tsk_retried','usr_recovery','2025-01-02T03:05:00.000+00:00')"
        )

        assert apply_migrations(database) == list(range(17, LATEST_VERSION + 1))
        migrated = database.fetch_one(
            "SELECT failure_at FROM system_error_acknowledgements "
            "WHERE source_kind='task' AND source_id='tsk_recovery'"
        )
        assert migrated["failure_at"] == failure_at
        retry_ack = database.fetch_one(
            "SELECT failure_at FROM system_error_acknowledgements "
            "WHERE source_kind='task' AND source_id='tsk_retried'"
        )
        assert retry_ack["failure_at"] == "2025-01-02T03:05:00.000+00:00"
        assert retry_ack["failure_at"] != later_failure_at
        assert database.fetch_all("PRAGMA foreign_key_check") == []

    def test_rebuild_rolls_back_on_failure(self, tmp_path, monkeypatch) -> None:
        """A rebuild that would orphan rows must not be recorded as applied."""
        settings = Settings(runtime_root=tmp_path / "rt3", log_to_file=False, _env_file=None)
        database = Database(settings)
        apply_migrations(database)

        # Simulate a rebuild whose copy statement fails part-way.
        from app.database import migrations as migration_module

        original = migration_module.MIGRATIONS
        broken = migration_module.Migration(
            LATEST_VERSION + 1,
            "deliberately broken rebuild",
            ["CREATE TABLE broken__new (id TEXT PRIMARY KEY)", "SELECT * FROM does_not_exist"],
            rebinds_foreign_keys=True,
        )
        try:
            migration_module.MIGRATIONS = [*original, broken]
            with pytest.raises(sqlite3.OperationalError):
                apply_migrations(database)
        finally:
            migration_module.MIGRATIONS = original

        assert database.schema_version() == LATEST_VERSION

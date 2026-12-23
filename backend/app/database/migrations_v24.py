"""Migration 24: a local full-text index for project documentation."""

from __future__ import annotations

V24_STATEMENTS: list[str] = [
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS project_documents_fts USING fts5(
        title,
        content,
        relative_path,
        content='project_documents',
        content_rowid='rowid',
        tokenize='unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS project_documents_fts_insert
    AFTER INSERT ON project_documents
    BEGIN
        INSERT INTO project_documents_fts(rowid,title,content,relative_path)
        VALUES(new.rowid,new.title,new.content,new.relative_path);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS project_documents_fts_delete
    AFTER DELETE ON project_documents
    BEGIN
        INSERT INTO project_documents_fts(project_documents_fts,rowid,title,content,relative_path)
        VALUES('delete',old.rowid,old.title,old.content,old.relative_path);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS project_documents_fts_update
    AFTER UPDATE OF title,content,relative_path ON project_documents
    BEGIN
        INSERT INTO project_documents_fts(project_documents_fts,rowid,title,content,relative_path)
        VALUES('delete',old.rowid,old.title,old.content,old.relative_path);
        INSERT INTO project_documents_fts(rowid,title,content,relative_path)
        VALUES(new.rowid,new.title,new.content,new.relative_path);
    END
    """,
    "INSERT INTO project_documents_fts(project_documents_fts) VALUES('rebuild')",
]

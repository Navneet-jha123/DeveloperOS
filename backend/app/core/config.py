"""Application configuration.

All configuration is supplied through environment variables prefixed with
``DEVELOPEROS_`` or an optional local ``.env`` file. Nothing environment
specific is hard-coded beyond safe defaults.

Because the repository lives inside the Dropbox folder, the mutable runtime
state (SQLite database, logs, temporary files) is kept *outside* the repository
by default. See ``docs/architecture.md`` for the rationale.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_APP_DATA_FALLBACK = Path.home() / ".local" / "share"


def default_runtime_root() -> Path:
    """Return the per-user directory that holds mutable runtime state."""
    local_appdata = os.environ.get("LOCALAPPDATA")
    base = Path(local_appdata) if local_appdata else LOCAL_APP_DATA_FALLBACK
    return base / "DeveloperOS"


class Settings(BaseSettings):
    """Runtime configuration for the Developer OS backend."""

    model_config = SettingsConfigDict(
        env_prefix="DEVELOPEROS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Developer OS"
    version: str = "0.1.0"
    environment: str = "local"
    api_prefix: str = "/api/v1"
    debug: bool = False

    runtime_root: Path = Field(default_factory=default_runtime_root)
    database_filename: str = "developer_os.db"

    log_level: str = "INFO"
    log_to_file: bool = True
    log_filename: str = "developer_os.log"
    log_max_bytes: int = 2_000_000
    log_backup_count: int = 3

    sqlite_timeout_seconds: float = 5.0
    default_page_size: int = 50
    max_page_size: int = 200

    # Startup reconciliation of tasks that were in flight when the process died.
    recover_interrupted_tasks: bool = True

    # ------------------------------------------------------------------ M01
    # OpenCode integration. Empty means "discover the running service".
    opencode_service_file: str = ""
    backup_directory: Path | None = None
    default_backup_verify_restore: bool = True
    session_ttl_seconds: int = 12 * 60 * 60
    device_token_ttl_seconds: int = 30 * 24 * 60 * 60
    pairing_code_ttl_seconds: int = 600

    # Workspace roots are the only places a prompt may run. Paths outside them
    # are rejected before any execution row or OpenCode session is created.
    workspace_roots: list[Path] = Field(
        default_factory=lambda: [Path.home() / "Dropbox" / "DeveloperOS"]
    )

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}")
        return level

    @field_validator("database_filename")
    @classmethod
    def _validate_filename(cls, value: str) -> str:
        name = value.strip()
        if not name or Path(name).name != name:
            raise ValueError("database_filename must be a bare file name")
        return name

    @property
    def data_dir(self) -> Path:
        return self.runtime_root / "data"

    @property
    def logs_dir(self) -> Path:
        return self.runtime_root / "logs"

    @property
    def tmp_dir(self) -> Path:
        return self.runtime_root / "tmp"

    @property
    def releases_dir(self) -> Path:
        return self.runtime_root / "releases"

    @property
    def database_path(self) -> Path:
        return self.data_dir / self.database_filename

    @property
    def backups_dir(self) -> Path:
        """Where verified snapshots are written.

        Kept outside Dropbox by default; the Dropbox target is opt-in.
        """
        return self.backup_directory or (self.runtime_root / "backups")

    def ensure_directories(self) -> None:
        """Create the runtime directory tree if it does not exist yet."""
        for path in (
            self.runtime_root,
            self.data_dir,
            self.logs_dir,
            self.tmp_dir,
            self.releases_dir,
            self.backups_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()

"""Logging configuration.

Console output is always enabled. File output is optional and writes to the
runtime log directory (outside the repository) so logs never sync to Dropbox.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from app.core.config import Settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
_CONFIGURED = False


def configure_logging(settings: Settings) -> None:
    """Configure the root logger once per process."""
    global _CONFIGURED

    root = logging.getLogger()
    level = getattr(logging, settings.log_level, logging.INFO)

    if _CONFIGURED:
        root.setLevel(level)
        return

    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)

    console = logging.StreamHandler(stream=sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    if settings.log_to_file:
        try:
            settings.logs_dir.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                filename=Path(settings.logs_dir) / settings.log_filename,
                maxBytes=settings.log_max_bytes,
                backupCount=settings.log_backup_count,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except OSError as exc:  # pragma: no cover - depends on the host
            root.warning("File logging disabled: %s", exc)

    # Keep third-party access logs at WARNING so our own logs stay readable.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    _CONFIGURED = True


def reset_logging_for_tests() -> None:
    """Allow tests to reconfigure logging with different settings."""
    global _CONFIGURED
    _CONFIGURED = False

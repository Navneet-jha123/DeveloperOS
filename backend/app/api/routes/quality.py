"""Fixed-profile local quality checks with bounded output and persisted history."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict

from app.api.dependencies import AuditDep, DatabaseDep, EventsDep, OwnerAuthDep, SettingsDep
from app.core.errors import ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry

router = APIRouter(prefix="/quality", tags=["quality"])
PROJECT_ROOT = Path(__file__).resolve().parents[4]
_RUN_LOCK = threading.Lock()
_OUTPUT_LIMIT = 32_000
_DIAGNOSTIC_LIMIT = 12
_DIAGNOSTIC_LINE_LIMIT = 500
_BACKEND_TEST_TIMEOUT_SECONDS = 1200
_BACKEND_SYNTAX_TIMEOUT_SECONDS = 60
_RUN_STALE_MINUTES = 25
_PROFILES = {
    "backend_tests": "Backend Python syntax and pytest suite",
    "frontend_lint": "Frontend lint",
    "frontend_build": "Frontend TypeScript and isolated production build",
}
_SECRET_PATTERN = re.compile(r"(?im)(api[_-]?key|access[_-]?token|password|secret)(\s*[:=]\s*).*$")
_PYTEST_FAILURE_LINE = re.compile(r"^(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+(.+))?$")
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_QUALITY_RUN_SELECT = """
SELECT current.*,
       (SELECT previous.id FROM quality_runs previous
        WHERE previous.profile=current.profile AND previous.rowid<current.rowid
        ORDER BY previous.rowid DESC LIMIT 1) AS previous_run_id,
       (SELECT previous.status FROM quality_runs previous
        WHERE previous.profile=current.profile AND previous.rowid<current.rowid
        ORDER BY previous.rowid DESC LIMIT 1) AS previous_status,
       (SELECT previous.output_text FROM quality_runs previous
        WHERE previous.profile=current.profile AND previous.rowid<current.rowid
        ORDER BY previous.rowid DESC LIMIT 1) AS previous_output_text
FROM quality_runs current
"""


class QualityRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: Literal["backend_tests", "frontend_lint", "frontend_build"]


def _safe_output(value: str) -> str:
    sanitized = _SECRET_PATTERN.sub(r"\1\2[REDACTED]", value)
    return sanitized[-_OUTPUT_LIMIT:]


def _quality_diagnostics(profile: str, run_status: str, output: str) -> dict:
    """Extract bounded evidence from retained output without inventing causes."""
    if run_status == "PASSED":
        return {
            "classification": "passed",
            "summary": "This recorded local check passed.",
            "findings": [],
            "next_step": None,
        }
    if run_status == "RUNNING":
        return {
            "classification": "running",
            "summary": "This local check is still running.",
            "findings": [],
            "next_step": None,
        }
    if run_status == "TIMED_OUT":
        return {
            "classification": "timeout",
            "summary": "The fixed local check exceeded its time limit.",
            "findings": [],
            "next_step": "Review the retained output; interrupted checks are not resumed automatically.",
        }
    if run_status == "UNAVAILABLE":
        return {
            "classification": "unavailable",
            "summary": "The fixed local check could not run to completion.",
            "findings": [],
            "next_step": "Check the recorded local tool or runtime availability details.",
        }
    if run_status != "FAILED":
        return {
            "classification": "unclassified",
            "summary": "No diagnostics are available for this recorded status.",
            "findings": [],
            "next_step": None,
        }

    if profile == "backend_tests":
        classification = "test_failure"
        summary = "Backend tests failed; findings are copied from retained pytest output."
        next_step = "Review the listed pytest node IDs and retained output, then rerun the fixed backend test profile."
        line_match = lambda line: _PYTEST_FAILURE_LINE.match(line) is not None
    elif profile == "frontend_lint":
        classification = "lint_failure"
        summary = "Frontend lint failed; findings are copied from retained lint output."
        next_step = "Review the listed lint output and rerun the fixed frontend lint profile after corrections."
        line_match = lambda line: bool(re.search(r"\b(?:error|warning)\b|[✖×]", line, re.IGNORECASE))
    elif profile == "frontend_build":
        classification = "build_failure"
        summary = "Frontend build failed; findings are copied from retained TypeScript or Vite output."
        next_step = "Review the listed build output and rerun the fixed frontend build profile after corrections."
        line_match = lambda line: bool(re.search(r"\berror\b|failed to resolve|could not resolve|✖", line, re.IGNORECASE))
    else:  # Profiles are fixed at request validation, kept defensive for old rows.
        classification = "unclassified_failure"
        summary = "The recorded check failed; no profile-specific diagnostics are available."
        next_step = "Inspect the retained output for this run."
        line_match = lambda line: False

    findings = []
    for raw_line in output.splitlines():
        line = _ANSI_ESCAPE.sub("", raw_line).strip()
        if line and line_match(line):
            findings.append(line[:_DIAGNOSTIC_LINE_LIMIT])
            if len(findings) >= _DIAGNOSTIC_LIMIT:
                break
    if not findings:
        summary += " No structured finding was recognized; inspect the retained output below."
    return {
        "classification": classification,
        "summary": summary,
        "findings": findings,
        "next_step": next_step,
    }


def _quality_run_payload(row) -> dict:
    result = dict(row)
    previous_id = result.pop("previous_run_id", None)
    previous_status = result.pop("previous_status", None)
    previous_output = str(result.pop("previous_output_text", None) or "")
    failure_states = {"FAILED", "TIMED_OUT", "UNAVAILABLE"}
    if previous_status is None:
        change = "FIRST_RUN"
    elif previous_status == "PASSED" and result["status"] in failure_states:
        change = "REGRESSION"
    elif result["status"] == "PASSED" and previous_status in failure_states:
        change = "RECOVERED"
    elif result["status"] in failure_states and previous_status in failure_states:
        change = "CONTINUING_FAILURE"
    elif result["status"] == previous_status:
        change = "NO_CHANGE"
    else:
        change = "STATUS_CHANGED"
    result["comparison"] = {
        "change": change,
        "previous_run_id": previous_id,
        "previous_status": previous_status,
    }
    result["test_regression"] = _test_regression(
        profile=str(result["profile"]),
        status=str(result["status"]),
        output=str(result["output_text"] or ""),
        previous_id=previous_id,
        previous_status=previous_status,
        previous_output=previous_output,
    )
    result["diagnostics"] = _quality_diagnostics(
        str(result["profile"]), str(result["status"]), str(result["output_text"] or "")
    )
    return result


def _pytest_failure_ids(output: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for raw_line in output.splitlines():
        line = _ANSI_ESCAPE.sub("", raw_line).strip()
        match = _PYTEST_FAILURE_LINE.match(line)
        if match is None:
            continue
        node_id = match.group(1).strip()
        if node_id and node_id not in seen:
            seen.add(node_id)
            found.append(node_id[:_DIAGNOSTIC_LINE_LIMIT])
            if len(found) >= 200:
                break
    return found


def _test_regression(
    *,
    profile: str,
    status: str,
    output: str,
    previous_id: str | None,
    previous_status: str | None,
    previous_output: str,
) -> dict[str, object]:
    if profile != "backend_tests":
        return {"applicable": False}

    current_observed = status == "PASSED" or (
        status == "FAILED" and "Backend pytest suite" in output
    )
    previous_observed = previous_status == "PASSED" or (
        previous_status == "FAILED" and "Backend pytest suite" in previous_output
    )
    current_failures = _pytest_failure_ids(output) if current_observed else []
    previous_failures = _pytest_failure_ids(previous_output) if previous_observed else []
    comparable = bool(previous_id and previous_observed and current_observed)
    current_set, previous_set = set(current_failures), set(previous_failures)
    return {
        "applicable": True,
        "baseline_run_id": previous_id if previous_observed else None,
        "baseline_available": bool(previous_id and previous_observed),
        "current_observed": current_observed,
        "current_failures": current_failures,
        "previous_failures": previous_failures if previous_id and previous_observed else [],
        "introduced": sorted(current_set - previous_set) if comparable else [],
        "resolved": sorted(previous_set - current_set) if comparable else [],
    }


def _runner_environment() -> dict[str, str]:
    """Pass only OS runtime paths to child checks, not ambient API credentials."""
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
    return {key: os.environ[key] for key in allowed if key in os.environ}


def _run_step(command: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_runner_environment(),
        timeout=timeout,
        check=False,
    )


def _execute(profile: str, runtime_tmp: Path, run_id: str) -> tuple[str, int | None, str]:
    frontend = PROJECT_ROOT / "frontend"
    backend = PROJECT_ROOT / "backend"
    if profile == "backend_tests":
        if importlib.util.find_spec("pytest") is None:
            return "UNAVAILABLE", None, "pytest is not installed in the active Developer OS Python environment."
        syntax_script = PROJECT_ROOT / "scripts" / "check_backend_syntax.py"
        try:
            syntax = _run_step(
                [sys.executable, str(syntax_script)],
                backend,
                _BACKEND_SYNTAX_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            output = str(exc.stdout or "") + str(exc.stderr or "")
            return "TIMED_OUT", None, _safe_output(
                output + f"\nPython syntax check timed out after {_BACKEND_SYNTAX_TIMEOUT_SECONDS} seconds."
            )
        except OSError as exc:
            return "UNAVAILABLE", None, _safe_output(str(exc))
        if syntax.returncode != 0:
            output = (syntax.stdout or "") + (syntax.stderr or "")
            return "FAILED", syntax.returncode, _safe_output(output)
        try:
            result = _run_step(
                [sys.executable, "-m", "pytest", "-q", "tests"],
                backend,
                _BACKEND_TEST_TIMEOUT_SECONDS,
            )
            output = "Python AST syntax check\n" + (syntax.stdout or "") + (syntax.stderr or "")
            output += "\nBackend pytest suite\n" + (result.stdout or "") + (result.stderr or "")
            return ("PASSED" if result.returncode == 0 else "FAILED"), result.returncode, _safe_output(output)
        except subprocess.TimeoutExpired as exc:
            output = str(exc.stdout or "") + str(exc.stderr or "")
            return "TIMED_OUT", None, _safe_output(
                output + f"\nTimed out after {_BACKEND_TEST_TIMEOUT_SECONDS} seconds."
            )
        except OSError as exc:
            return "UNAVAILABLE", None, _safe_output(str(exc))

    npm = shutil.which("npm.cmd") or shutil.which("npm")
    node = shutil.which("node.exe") or shutil.which("node")
    if npm is None or node is None or not frontend.is_dir():
        return "UNAVAILABLE", None, "Node.js and npm are required and were not found in PATH."
    if profile == "frontend_lint":
        try:
            command = ["cmd.exe", "/d", "/s", "/c", "npm run lint"] if sys.platform == "win32" else [npm, "run", "lint"]
            result = _run_step(command, frontend, 180)
            output = (result.stdout or "") + (result.stderr or "")
            return ("PASSED" if result.returncode == 0 else "FAILED"), result.returncode, _safe_output(output)
        except subprocess.TimeoutExpired as exc:
            output = str(exc.stdout or "") + str(exc.stderr or "")
            return "TIMED_OUT", None, _safe_output(output + "\nTimed out after 180 seconds.")
        except OSError as exc:
            return "UNAVAILABLE", None, _safe_output(str(exc))

    tsc = frontend / "node_modules" / "typescript" / "bin" / "tsc"
    vite = frontend / "node_modules" / "vite" / "bin" / "vite.js"
    if not tsc.exists() or not vite.exists():
        return "UNAVAILABLE", None, "Frontend dependencies are missing. Run npm install in frontend first."
    runtime_tmp.mkdir(parents=True, exist_ok=True)
    build_dir = Path(tempfile.mkdtemp(prefix=f"quality-{run_id}-", dir=runtime_tmp))
    try:
        typecheck = _run_step([node, str(tsc), "-b"], frontend, 180)
        output = "TypeScript check\n" + (typecheck.stdout or "") + (typecheck.stderr or "")
        if typecheck.returncode != 0:
            return "FAILED", typecheck.returncode, _safe_output(output)
        build = _run_step([node, str(vite), "build", "--outDir", str(build_dir)], frontend, 180)
        output += "\nVite production build\n" + (build.stdout or "") + (build.stderr or "")
        return ("PASSED" if build.returncode == 0 else "FAILED"), build.returncode, _safe_output(output)
    except subprocess.TimeoutExpired as exc:
        output = (str(exc.stdout or "") + str(exc.stderr or ""))
        return "TIMED_OUT", None, _safe_output(output + "\nBuild verification timed out.")
    except OSError as exc:
        return "UNAVAILABLE", None, _safe_output(str(exc))
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)


@router.get("/profiles")
def list_profiles(auth: OwnerAuthDep) -> list[dict[str, str]]:
    return [{"id": key, "label": value} for key, value in _PROFILES.items()]


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def start_quality_run(
    payload: QualityRunRequest,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    events: EventsDep,
    settings: SettingsDep,
    audit: AuditDep,
) -> dict:
    if not _RUN_LOCK.acquire(blocking=False):
        raise ConflictError("Another quality run is in progress", code="QUALITY_RUN_BUSY")
    run_id, started_at = new_id("quality"), utc_now_iso()
    profile_label = _PROFILES[payload.profile]
    try:
        cutoff = (datetime.now(UTC) - timedelta(minutes=_RUN_STALE_MINUTES)).isoformat(timespec="milliseconds")
        with db.transaction() as conn:
            conn.execute(
                "UPDATE quality_runs SET status='UNAVAILABLE',finished_at=?,output_text=? "
                "WHERE status='RUNNING' AND started_at<?",
                (started_at, "Backend restarted before this check finished; it was not restarted automatically.", cutoff),
            )
            if conn.execute("SELECT 1 FROM quality_runs WHERE status='RUNNING' LIMIT 1").fetchone():
                raise ConflictError("Another quality run is in progress", code="QUALITY_RUN_BUSY")
            conn.execute(
                "INSERT INTO quality_runs(id,profile,status,command_label,started_at,actor) VALUES(?,?,'RUNNING',?,?,?)",
                (run_id, payload.profile, profile_label, started_at, auth.user.id),
            )
        events.emit(channel="system", event_type="quality.started", payload={"run_id": run_id, "profile": payload.profile})
        started_clock = time.monotonic()
        try:
            run_status, exit_code, output = _execute(payload.profile, settings.tmp_dir, run_id)
        except Exception as exc:  # Keep a terminal history row even for runner errors.
            run_status, exit_code = "UNAVAILABLE", None
            output = _safe_output(f"Quality runner failed: {type(exc).__name__}: {exc}")
        # Keep redaction at the persistence boundary too. This remains safe if a
        # future fixed runner or test double returns unsanitized output.
        output = _safe_output(output)
        duration_ms = int((time.monotonic() - started_clock) * 1000)
        finished_at = utc_now_iso()
        db.execute(
            "UPDATE quality_runs SET status=?,exit_code=?,duration_ms=?,output_text=?,finished_at=? WHERE id=?",
            (run_status, exit_code, duration_ms, output, finished_at, run_id),
        )
        audit.record(AuditEntry(actor=auth.user.id, action="quality.run", entity_type="quality_run", entity_id=run_id, detail={"profile": payload.profile, "status": run_status, "duration_ms": duration_ms}))
        events.emit(channel="system", event_type="quality.finished", payload={"run_id": run_id, "profile": payload.profile, "status": run_status, "duration_ms": duration_ms})
        return get_quality_run(run_id, auth, db)
    finally:
        _RUN_LOCK.release()


@router.get("/runs")
def list_quality_runs(
    auth: OwnerAuthDep,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    _mark_stale_runs(db)
    rows = db.fetch_all(_QUALITY_RUN_SELECT + " ORDER BY current.rowid DESC LIMIT ?", (limit,))
    count = db.fetch_one("SELECT COUNT(*) AS n FROM quality_runs")
    return {"items": [_quality_run_payload(row) for row in rows], "total": int(count["n"]) if count else 0}


def _mark_stale_runs(db: DatabaseDep) -> None:
    cutoff = (datetime.now(UTC) - timedelta(minutes=_RUN_STALE_MINUTES)).isoformat(timespec="milliseconds")
    finished = utc_now_iso()
    db.execute(
        "UPDATE quality_runs SET status='UNAVAILABLE',finished_at=?,output_text=? "
        "WHERE status='RUNNING' AND started_at<?",
        (finished, "Backend restarted before this check finished; it was not restarted automatically.", cutoff),
    )


@router.get("/report")
def quality_report(auth: OwnerAuthDep, db: DatabaseDep) -> dict:
    """Summarize the latest real result for every required local release check."""
    _mark_stale_runs(db)
    latest = []
    for profile, label in _PROFILES.items():
        row = db.fetch_one(
            "SELECT id,status,exit_code,duration_ms,started_at,finished_at "
            "FROM quality_runs WHERE profile=? ORDER BY rowid DESC LIMIT 1",
            (profile,),
        )
        latest.append({"profile": profile, "label": label, **(dict(row) if row else {"id": None, "status": "MISSING", "exit_code": None, "duration_ms": 0, "started_at": None, "finished_at": None})})
    return {
        "ready": all(item["status"] == "PASSED" for item in latest),
        "basis": "latest recorded result for each required local check",
        "generated_at": utc_now_iso(),
        "checks": latest,
    }


@router.get("/runs/{run_id}")
def get_quality_run(run_id: str, auth: OwnerAuthDep, db: DatabaseDep) -> dict:
    row = db.fetch_one(_QUALITY_RUN_SELECT + " WHERE current.id=?", (run_id,))
    if row is None:
        raise NotFoundError("Quality run not found", code="QUALITY_RUN_NOT_FOUND")
    return _quality_run_payload(row)

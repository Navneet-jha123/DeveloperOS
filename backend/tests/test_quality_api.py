"""Fixed-profile quality runner persistence and access control."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys

from app.api.routes import quality


def test_profiles_are_fixed_and_authenticated(client):
    response = client.get("/api/v1/quality/profiles")
    assert response.status_code == 200
    assert {profile["id"] for profile in response.json()} == {
        "backend_tests", "frontend_lint", "frontend_build"
    }


def test_backend_test_profile_timeout_covers_observed_full_suite(monkeypatch, tmp_path):
    observed = []

    def complete(command, cwd, timeout):
        observed.append((command, cwd, timeout))
        output = (
            "432 passed"
            if "pytest" in command
            else "Python AST syntax check passed: 1 source files parsed."
        )
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(quality, "_run_step", complete)
    status, exit_code, output = quality._execute("backend_tests", tmp_path, "quality_test")

    assert status == "PASSED"
    assert exit_code == 0
    assert "432 passed" in output
    assert [call[2] for call in observed] == [60, 1200]
    assert "check_backend_syntax.py" in observed[0][0][1]
    assert observed[1][0][1:4] == ["-m", "pytest", "-q"]


def test_backend_syntax_checker_parses_sources_without_side_effects():
    checker = Path(quality.PROJECT_ROOT) / "scripts" / "check_backend_syntax.py"
    result = subprocess.run(
        [sys.executable, str(checker)],
        cwd=quality.PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Python AST syntax check passed:" in result.stdout


def test_live_full_suite_is_not_marked_stale_after_ten_minutes(client):
    db = client.app.state.db
    now = datetime.now(UTC)
    still_running = (now - timedelta(minutes=12)).isoformat(timespec="milliseconds")
    abandoned = (now - timedelta(minutes=31)).isoformat(timespec="milliseconds")
    db.execute(
        "INSERT INTO quality_runs(id,profile,status,command_label,started_at,actor) "
        "VALUES(?,?,?,?,?,?)",
        ("quality_slow", "backend_tests", "RUNNING", "Backend Python syntax and pytest suite", still_running, "owner"),
    )
    db.execute(
        "INSERT INTO quality_runs(id,profile,status,command_label,started_at,actor) "
        "VALUES(?,?,?,?,?,?)",
        ("quality_abandoned", "backend_tests", "RUNNING", "Backend Python syntax and pytest suite", abandoned, "owner"),
    )

    response = client.get("/api/v1/quality/runs")
    assert response.status_code == 200, response.text
    statuses = {item["id"]: item["status"] for item in response.json()["items"]}
    assert statuses["quality_slow"] == "RUNNING"
    assert statuses["quality_abandoned"] == "UNAVAILABLE"


def test_run_persists_output_and_history(client, monkeypatch):
    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("PASSED", 0, "4 passed")
    )
    response = client.post("/api/v1/quality/runs", json={"profile": "backend_tests"})
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "PASSED"
    assert result["output_text"] == "4 passed"
    assert result["finished_at"]
    history = client.get("/api/v1/quality/runs")
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["id"] == result["id"]


def test_run_rejects_arbitrary_command(client):
    response = client.post(
        "/api/v1/quality/runs",
        json={"profile": "backend_tests", "command": "whoami"},
    )
    assert response.status_code == 422


def test_failed_run_exposes_bounded_evidence_without_leaking_secrets(client, monkeypatch):
    output = "\n".join(
        [f"FAILED tests/test_tasks.py::test_case_{index} - AssertionError: observed mismatch" for index in range(20)]
        + ["API_KEY=must-not-appear-in-diagnostics"]
    )
    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("FAILED", 1, output)
    )

    response = client.post("/api/v1/quality/runs", json={"profile": "backend_tests"})
    assert response.status_code == 201, response.text
    diagnostics = response.json()["diagnostics"]
    assert diagnostics["classification"] == "test_failure"
    assert len(diagnostics["findings"]) == 12
    assert "tests/test_tasks.py::test_case_0" in diagnostics["findings"][0]
    assert "must-not-appear-in-diagnostics" not in response.text
    assert diagnostics["next_step"]

    history = client.get("/api/v1/quality/runs")
    assert history.status_code == 200
    assert history.json()["items"][0]["diagnostics"] == diagnostics


def test_quality_history_marks_regressions_and_recoveries(client, monkeypatch):
    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("PASSED", 0, "passed")
    )
    passing = client.post("/api/v1/quality/runs", json={"profile": "frontend_lint"}).json()
    assert passing["comparison"]["change"] == "FIRST_RUN"
    assert passing["comparison"]["previous_run_id"] is None

    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("FAILED", 1, "error: rule failed")
    )
    failed = client.post("/api/v1/quality/runs", json={"profile": "frontend_lint"}).json()
    assert failed["comparison"] == {
        "change": "REGRESSION",
        "previous_run_id": passing["id"],
        "previous_status": "PASSED",
    }
    assert client.get(f"/api/v1/quality/runs/{failed['id']}").json()["comparison"] == failed["comparison"]

    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("PASSED", 0, "passed again")
    )
    recovered = client.post("/api/v1/quality/runs", json={"profile": "frontend_lint"}).json()
    assert recovered["comparison"]["change"] == "RECOVERED"
    assert recovered["comparison"]["previous_run_id"] == failed["id"]


def test_backend_quality_history_compares_observed_pytest_node_ids(client, monkeypatch):
    output = "Python AST syntax check passed\nBackend pytest suite\nFAILED tests/test_demo.py::test_old - assertion failed"
    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("FAILED", 1, output)
    )
    first = client.post("/api/v1/quality/runs", json={"profile": "backend_tests"}).json()
    assert first["test_regression"] == {
        "applicable": True,
        "baseline_run_id": None,
        "baseline_available": False,
        "current_observed": True,
        "current_failures": ["tests/test_demo.py::test_old"],
        "previous_failures": [],
        "introduced": [],
        "resolved": [],
    }

    output = (
        "Python AST syntax check passed\nBackend pytest suite\n"
        "FAILED tests/test_demo.py::test_new - assertion failed\n"
        "FAILED tests/test_demo.py::test_old - assertion failed"
    )
    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("FAILED", 1, output)
    )
    second = client.post("/api/v1/quality/runs", json={"profile": "backend_tests"}).json()
    assert second["test_regression"]["baseline_run_id"] == first["id"]
    assert second["test_regression"]["introduced"] == ["tests/test_demo.py::test_new"]
    assert second["test_regression"]["resolved"] == []

    monkeypatch.setattr(
        quality,
        "_execute",
        lambda profile, runtime_tmp, run_id: ("PASSED", 0, "Backend pytest suite\n2 passed"),
    )
    recovered = client.post("/api/v1/quality/runs", json={"profile": "backend_tests"}).json()
    assert recovered["test_regression"]["current_failures"] == []
    assert recovered["test_regression"]["resolved"] == [
        "tests/test_demo.py::test_new",
        "tests/test_demo.py::test_old",
    ]
    assert "previous_output_text" not in recovered


def test_release_report_uses_latest_result_for_each_profile(client, monkeypatch):
    initial = client.get("/api/v1/quality/report")
    assert initial.status_code == 200, initial.text
    assert initial.json()["ready"] is False
    assert {item["status"] for item in initial.json()["checks"]} == {"MISSING"}

    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("PASSED", 0, "checks passed")
    )
    for profile in ("backend_tests", "frontend_lint", "frontend_build"):
        assert client.post("/api/v1/quality/runs", json={"profile": profile}).status_code == 201
    assert client.get("/api/v1/quality/report").json()["ready"] is True

    monkeypatch.setattr(
        quality, "_execute", lambda profile, runtime_tmp, run_id: ("FAILED", 1, "failure")
    )
    assert client.post("/api/v1/quality/runs", json={"profile": "frontend_lint"}).status_code == 201
    assert client.get("/api/v1/quality/report").json()["ready"] is False

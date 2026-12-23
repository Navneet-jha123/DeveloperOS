"""Serve the built dashboard and exercise every endpoint it calls.

This is the closest thing to "the dashboard works" that can run without a
browser. It proves:

* the built assets are served and the entry bundle is real JavaScript;
* every ``api.*`` call in ``frontend/src/api.ts`` returns 200;
* the response bodies carry the fields ``App.tsx`` reads;
* the approval gate, device pairing and backup round trip behave through the
  same HTTP surface the browser uses.

What it does **not** prove, and should not be reported as proven: that React
renders, that CSS looks right, or that the page's WebSocket connects. Those need
a human or a headless browser. See docs/m01-implementation-plan.md.

Usage (from the repository root, with the venv active):

    python scripts/dashboard_smoke.py

By default it uses ``frontend/dist``; set ``DEVELOPEROS_FRONTEND_DIST`` to use
another production build directory. The backend runtime is always isolated in
a unique temporary directory, which is removed on exit.
"""

from __future__ import annotations

import atexit
import http.server
import os
import pathlib
import re
import shutil
import socketserver
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
TESTS_ROOT = BACKEND_ROOT / "tests"
DIST = pathlib.Path(
    os.environ.get("DEVELOPEROS_FRONTEND_DIST", str(REPO_ROOT / "frontend" / "dist"))
).resolve()

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(TESTS_ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.logging import reset_logging_for_tests  # noqa: E402
from app.core.utils import utc_now  # noqa: E402
from app.main import create_app  # noqa: E402
from fake_opencode import FakeOpenCode, create_fake_app, write_service_file  # noqa: E402


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def log_message(self, *args):  # noqa: ANN002
        pass


def main() -> int:
    if not (DIST / "index.html").exists():
        print(f"{DIST} has no build. Run: cd frontend && npm run build", file=sys.stderr)
        return 2

    failures: list[str] = []
    checks = 0

    def check(label: str, ok: bool, detail: str = "") -> None:
        nonlocal checks
        checks += 1
        print(f"  {'PASS' if ok else 'FAIL'}  {label}")
        if not ok:
            failures.append(label)
            if detail:
                print(f"        {detail}")

    # --------------------------------------------------------- static assets
    static = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    static_port = static.server_address[1]
    threading.Thread(target=static.serve_forever, daemon=True).start()
    print(f"static: http://127.0.0.1:{static_port}")

    with httpx.Client(base_url=f"http://127.0.0.1:{static_port}") as site:
        index = site.get("/")
        check("index.html served", index.status_code == 200)
        check("title is Developer OS", "<title>Developer OS</title>" in index.text)
        check("React root present", '<div id="root">' in index.text)

        js_match = re.search(r'src="(/assets/[^"]+\.js)"', index.text)
        css_match = re.search(r'href="(/assets/[^"]+\.css)"', index.text)
        check("entry script referenced", js_match is not None)
        check("stylesheet referenced", css_match is not None)

        if js_match:
            js = site.get(js_match.group(1))
            check("bundle served", js.status_code == 200 and len(js.content) > 100_000)
            check("bundle is javascript", "javascript" in js.headers.get("content-type", ""))
            # A raw "/src/..." specifier in the output would mean the build did not
            # resolve an import, which only shows up at runtime in a browser.
            check("no unresolved source imports", "/src/main.tsx" not in js.text)
        if css_match:
            css = site.get(css_match.group(1))
            check("stylesheet served", css.status_code == 200 and len(css.content) > 100)

        check("favicon served", site.get("/favicon.svg").status_code == 200)

    # ----------------------------------------------------------- real backend
    # Use a unique throwaway directory. Never remove a fixed repository path:
    # callers may already have data there from another run.
    runtime = pathlib.Path(tempfile.mkdtemp(prefix="developeros-dashboard-smoke-"))
    atexit.register(shutil.rmtree, runtime, ignore_errors=True)
    workspace = runtime / "workspace"
    workspace.mkdir(parents=True)

    # Use a local fake service so this smoke never reads or calls the user's
    # installed OpenCode service, even when its service.json is present.
    fake_state = FakeOpenCode()
    fake_server = uvicorn.Server(
        uvicorn.Config(create_fake_app(fake_state), host="127.0.0.1", port=0, log_level="error")
    )
    fake_thread = threading.Thread(target=fake_server.run, daemon=True)
    fake_thread.start()
    for _ in range(300):
        if fake_server.started and fake_server.servers:
            break
        time.sleep(0.01)
    else:
        print("fake OpenCode service did not start", file=sys.stderr)
        fake_server.should_exit = True
        fake_thread.join(timeout=5)
        return 2
    fake_port = fake_server.servers[0].sockets[0].getsockname()[1]
    fake_service_file = runtime / "fake-opencode-service.json"
    write_service_file(fake_service_file, f"http://127.0.0.1:{fake_port}")

    settings = Settings(
        runtime_root=runtime / "rt",
        log_to_file=False,
        log_level="ERROR",
        environment="smoke",
        workspace_roots=[workspace],
        opencode_service_file=str(fake_service_file),
        _env_file=None,
    )
    reset_logging_for_tests()
    app = create_app(settings)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(300):
        if server.started and server.servers:
            break
        time.sleep(0.01)
    else:
        print("backend did not start", file=sys.stderr)
        return 2

    api_port = server.servers[0].sockets[0].getsockname()[1]
    print(f"api:    http://127.0.0.1:{api_port}")

    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{api_port}", timeout=20) as api:
            # The login screen probes this with no token.
            check("anonymous /agent/health", api.get("/api/v1/agent/health").status_code == 200)

            password = (
                settings.runtime_root / "secrets" / "bootstrap.txt"
            ).read_text(encoding="utf-8").split("password: ")[1].strip()
            login = api.post(
                "/api/v1/auth/login", json={"username": "owner", "password": password}
            )
            check("login", login.status_code == 200, login.text[:200])
            api.headers["Authorization"] = f"Bearer {login.json()['token']}"

            check("auth/me", api.get("/api/v1/auth/me").json()["user"]["username"] == "owner")

            # Exactly the fan-out in App.tsx refresh().
            for label, path in {
                "agent/status": "/api/v1/agent/status",
                "projects": "/api/v1/projects",
                "tasks": "/api/v1/tasks",
                "approvals PENDING": "/api/v1/approvals?status=PENDING",
                "executions": "/api/v1/executions",
                "devices": "/api/v1/devices",
                "backups": "/api/v1/backups",
                "system/resources": "/api/v1/system/resources",
                "system/resource samples": "/api/v1/system/resources/samples",
                "system/audit": "/api/v1/system/audit",
                "system/priorities today": "/api/v1/system/priorities/today",
            }.items():
                response = api.get(path)
                check(f"GET {label}", response.status_code == 200, response.text[:200])

            resource_thresholds_url = "/api/v1/system/resources/thresholds"
            thresholds = api.get(resource_thresholds_url)
            check(
                "GET system/resource thresholds",
                thresholds.status_code == 200 and thresholds.json().get("configured_count") == 0,
                thresholds.text[:200],
            )
            threshold_save = api.patch(
                resource_thresholds_url,
                json={"memory_used_percent": 99, "disk_used_percent": 100},
            )
            check(
                "save memory and disk alert thresholds",
                threshold_save.status_code == 200
                and threshold_save.json().get("changed") is True
                and threshold_save.json()["metrics"]["disk_used_percent"]["threshold_percent"] == 100,
                threshold_save.text[:200],
            )
            threshold_partial = api.patch(
                resource_thresholds_url, json={"memory_used_percent": 98}
            )
            check(
                "partial threshold update preserves other metric",
                threshold_partial.status_code == 200
                and threshold_partial.json()["metrics"]["disk_used_percent"]["threshold_percent"] == 100,
                threshold_partial.text[:200],
            )
            threshold_clear = api.patch(
                resource_thresholds_url,
                json={"memory_used_percent": None, "disk_used_percent": None},
            )
            check(
                "disable both resource alert thresholds",
                threshold_clear.status_code == 200
                and threshold_clear.json().get("configured_count") == 0,
                threshold_clear.text[:200],
            )

            status = api.get("/api/v1/agent/status").json()
            check("status.agent.accepting_work", "accepting_work" in status["agent"])
            check("status.opencode.available", "available" in status["opencode"])
            check("status.counts.approvals_pending", "approvals_pending" in status["counts"])
            saved_resource_sample = api.post("/api/v1/system/resources/samples")
            check("save an explicit system resource sample", saved_resource_sample.status_code == 201, saved_resource_sample.text[:200])
            resource_history = api.get("/api/v1/system/resources/samples?limit=5")
            check(
                "read the saved resource sample",
                resource_history.status_code == 200
                and any(item["id"] == saved_resource_sample.json().get("id") for item in resource_history.json().get("items", []))
                and "path" not in saved_resource_sample.json().get("storage", {}),
                resource_history.text[:200],
            )
            audit_review = api.get(
                "/api/v1/system/audit",
                params={"action": "system.resources.sample", "entity_type": "system_resource_sample"},
            )
            check(
                "review resource sample audit metadata only",
                audit_review.status_code == 200
                and any(item["entity_id"] == str(saved_resource_sample.json().get("id")) for item in audit_review.json().get("items", []))
                and all("detail" not in item for item in audit_review.json().get("items", [])),
                audit_review.text[:200],
            )
            sessions = api.get("/api/v1/opencode/sessions?limit=8")
            if status["opencode"]["available"]:
                check("GET opencode/sessions", sessions.status_code == 200, sessions.text[:200])
            else:
                unavailable = sessions.status_code == 503 and sessions.json().get("error", {}).get("code") == "OPENCODE_UNAVAILABLE"
                check("OpenCode sessions report unavailable service", unavailable, sessions.text[:200])

            project = api.post("/api/v1/projects", json={"name": "Dashboard", "description": ""})
            check("create project", project.status_code == 201, project.text[:200])
            project_id = project.json()["id"]
            idea = api.post(
                "/api/v1/ideas",
                json={
                    "project_id": project_id,
                    "title": "Dashboard smoke idea",
                    "problem_statement": "Keep local project tasks easy to review.",
                    "target_users": "Laptop owner",
                    "proposed_solution": "Create a local project plan.",
                    "source_url": "https://example.org/research?access_token=discard-me#source",
                },
            )
            idea_id = idea.json().get("id", "missing-idea-id") if idea.status_code == 201 else "missing-idea-id"
            check(
                "capture user-sourced project idea",
                idea.status_code == 201
                and idea.json().get("status") == "CAPTURED"
                and idea.json().get("source_url") == "https://example.org/research"
                and "discard-me" not in idea.text,
                idea.text[:200],
            )
            idea_review = api.post(
                f"/api/v1/ideas/{idea_id}/reviews",
                json={
                    "problem_clarity": 5,
                    "user_evidence": 3,
                    "technical_feasibility": 4,
                    "resource_fit": 5,
                    "differentiation": 2,
                    "rationale": "Smoke evidence is user-entered and locally feasible.",
                },
            )
            check(
                "review captured idea using persisted evidence ratings",
                idea_review.status_code == 201
                and idea_review.json().get("latest_review", {}).get("score_percent") == 76,
                idea_review.text[:200],
            )
            idea_decision = api.post(
                f"/api/v1/ideas/{idea_id}/decision",
                json={"status": "SELECTED", "note": "Proceed with the local plan."},
            )
            check(
                "select idea after current review",
                idea_decision.status_code == 200 and idea_decision.json().get("status") == "SELECTED",
                idea_decision.text[:200],
            )
            idea_plan = api.post(
                f"/api/v1/ideas/{idea_id}/promote",
                json={"project_id": project_id, "requirements": ["Keep records local"]},
            )
            idea_plan_id = idea_plan.json().get("plan_id") if idea_plan.status_code == 200 else None
            check(
                "promote selected idea into a linked project plan",
                idea_plan.status_code == 200
                and idea_plan.json().get("created") is True
                and idea_plan.json().get("idea", {}).get("status") == "PROMOTED",
                idea_plan.text[:200],
            )
            repeated_idea_plan = api.post(
                f"/api/v1/ideas/{idea_id}/promote", json={"project_id": project_id}
            )
            check(
                "idea-to-plan promotion retry is idempotent",
                repeated_idea_plan.status_code == 200
                and repeated_idea_plan.json().get("created") is False
                and repeated_idea_plan.json().get("plan_id") == idea_plan_id,
                repeated_idea_plan.text[:200],
            )
            plan_roadmap = api.get(f"/api/v1/plans/{idea_plan_id}/roadmap")
            check(
                "GET plan dependency roadmap",
                plan_roadmap.status_code == 200
                and plan_roadmap.json().get("basis") == "saved_task_dependencies"
                and plan_roadmap.json().get("timeline_estimate") is None,
                plan_roadmap.text[:200],
            )
            decision = api.post(
                f"/api/v1/projects/{project_id}/memory",
                json={"kind": "DECISION", "title": "Local storage", "content": "Keep metadata on device."},
            )
            check("create a project decision", decision.status_code == 201, decision.text[:200])
            memory_id = decision.json().get("id", "missing-memory-id")
            revised = api.patch(
                f"/api/v1/memory/{memory_id}",
                json={"kind": "DECISION", "title": "Local storage", "content": "Keep project metadata on this device."},
            )
            check("revise a project decision", revised.status_code == 200, revised.text[:200])
            archived_decision = api.post(f"/api/v1/memory/{memory_id}/archive")
            check("archive a project decision", archived_decision.status_code == 200, archived_decision.text[:200])
            decision_history = api.get(f"/api/v1/memory/{memory_id}/history")
            check(
                "decision history preserves every revision",
                decision_history.status_code == 200
                and [item["change_type"] for item in decision_history.json().get("items", [])] == ["CREATED", "UPDATED", "ARCHIVED"],
                decision_history.text[:200],
            )
            memory_export = api.get(f"/api/v1/projects/{project_id}/memory/export")
            check(
                "project memory export includes its history",
                memory_export.status_code == 200
                and memory_export.json().get("version") == 2
                and len(memory_export.json().get("history", [])) == 3,
                memory_export.text[:200],
            )
            documentation = workspace / "docs"
            documentation.mkdir()
            (documentation / "architecture.md").write_text(
                "The local event store keeps the project history durable.", encoding="utf-8"
            )
            indexed_docs = api.post(
                f"/api/v1/projects/{project_id}/documents/index",
                json={"workspace_path": str(workspace)},
            )
            check(
                "index project documentation",
                indexed_docs.status_code == 200 and indexed_docs.json().get("indexed_count") == 1,
                indexed_docs.text[:200],
            )
            document_list = api.get(f"/api/v1/projects/{project_id}/documents")
            document_id = document_list.json()["items"][0]["id"] if document_list.status_code == 200 and document_list.json()["items"] else None
            check(
                "document metadata omits absolute workspace paths",
                document_id is not None
                and document_list.json()["items"][0]["relative_path"] == "docs/architecture.md"
                and "workspace_path" not in document_list.json()["items"][0],
            )
            document_search = api.get(
                f"/api/v1/projects/{project_id}/documents/search", params={"query": "event store"}
            )
            check(
                "search project documentation",
                document_search.status_code == 200
                and document_search.json().get("count") == 1
                and "event store" in document_search.json()["items"][0]["snippet"],
                document_search.text[:200],
            )
            if document_id:
                document_detail = api.get(
                    f"/api/v1/projects/{project_id}/documents/{document_id}"
                )
                check(
                    "read indexed document",
                    document_detail.status_code == 200
                    and "history durable" in document_detail.json().get("content", ""),
                    document_detail.text[:200],
                )
            global_search = api.get("/api/v1/search", params={"q": "architecture"})
            check(
                "cross-module search finds document metadata",
                global_search.status_code == 200
                and any(item["kind"] == "document" for item in global_search.json()["items"]),
            )
            check(
                "cross-module search omits document bodies",
                "event store keeps" not in global_search.text,
            )
            repeated_docs = api.post(
                f"/api/v1/projects/{project_id}/documents/index",
                json={"workspace_path": str(workspace)},
            )
            check(
                "document re-index is idempotent",
                repeated_docs.status_code == 200 and repeated_docs.json().get("unchanged_count") == 1,
                repeated_docs.text[:200],
            )
            dashboard_task = api.post(
                f"/api/v1/tasks?project_id={project_id}",
                json={"title": "From the dashboard", "priority": "HIGH"},
            )
            check("create task", dashboard_task.status_code == 201, dashboard_task.text[:200])
            daily_priorities = api.get("/api/v1/system/priorities/today")
            check(
                "daily priorities use persisted tasks",
                daily_priorities.status_code == 200
                and any(item["id"] == dashboard_task.json()["id"] for item in daily_priorities.json()["tasks_by_priority"]),
                daily_priorities.text[:200],
            )
            calendar_now = datetime.now().astimezone()
            calendar_event = api.post(
                "/api/v1/calendar/events",
                json={
                    "title": "Dashboard calendar smoke",
                    "description": "A saved calendar event.",
                    "starts_at": (calendar_now - timedelta(minutes=1)).isoformat(),
                    "ends_at": (calendar_now + timedelta(minutes=15)).isoformat(),
                    "timezone_name": str(calendar_now.tzinfo),
                    "project_id": project_id,
                },
            )
            check("create calendar event", calendar_event.status_code == 201, calendar_event.text[:200])
            calendar_id = calendar_event.json().get("id") if calendar_event.status_code == 201 else None
            calendar_list = api.get("/api/v1/calendar/events")
            check(
                "list saved calendar event",
                calendar_list.status_code == 200
                and any(item["id"] == calendar_id for item in calendar_list.json().get("items", [])),
                calendar_list.text[:200],
            )
            calendar_today = api.get("/api/v1/system/priorities/today")
            check(
                "daily priorities include today's calendar event",
                calendar_today.status_code == 200
                and any(item["id"] == calendar_id for item in calendar_today.json().get("calendar_events", [])),
                calendar_today.text[:200],
            )
            if calendar_id:
                edited_calendar_event = api.patch(
                    f"/api/v1/calendar/events/{calendar_id}",
                    json={"title": "Edited calendar smoke"},
                )
                check(
                    "edit scheduled calendar event",
                    edited_calendar_event.status_code == 200
                    and edited_calendar_event.json().get("title") == "Edited calendar smoke",
                    edited_calendar_event.text[:200],
                )
                completed_calendar_event = api.post(f"/api/v1/calendar/events/{calendar_id}/complete")
                check(
                    "complete calendar event",
                    completed_calendar_event.status_code == 200
                    and completed_calendar_event.json().get("status") == "COMPLETED",
                    completed_calendar_event.text[:200],
                )
            cancel_event = api.post(
                "/api/v1/calendar/events",
                json={
                    "title": "Calendar cancel smoke",
                    "starts_at": (calendar_now + timedelta(days=2)).isoformat(),
                    "ends_at": (calendar_now + timedelta(days=2, minutes=30)).isoformat(),
                    "timezone_name": str(calendar_now.tzinfo),
                },
            )
            check("create cancellable calendar event", cancel_event.status_code == 201, cancel_event.text[:200])
            if cancel_event.status_code == 201:
                cancelled_calendar_event = api.post(
                    f"/api/v1/calendar/events/{cancel_event.json()['id']}/cancel"
                )
                check(
                    "cancel calendar event",
                    cancelled_calendar_event.status_code == 200
                    and cancelled_calendar_event.json().get("status") == "CANCELLED",
                    cancelled_calendar_event.text[:200],
                )

            failure_task = api.post(
                f"/api/v1/tasks?project_id={project_id}",
                json={"title": "Private failure smoke task"},
            )
            check("create recovery test task", failure_task.status_code == 201, failure_task.text[:200])
            if failure_task.status_code == 201:
                failure_task_id = failure_task.json()["id"]
                for target_status in ("QUEUED", "RUNNING", "FAILED"):
                    moved = api.post(
                        f"/api/v1/tasks/{failure_task_id}/transition",
                        json={"status": target_status, "error_message": "private smoke message" if target_status == "FAILED" else ""},
                    )
                    check(f"record task state {target_status}", moved.status_code == 200, moved.text[:200])
                open_errors = api.get("/api/v1/system/errors?unacknowledged_only=true")
                check(
                    "recovery feed contains safe failure metadata",
                    open_errors.status_code == 200
                    and any(item["id"] == failure_task_id and item["kind"] == "task" for item in open_errors.json()["items"])
                    and "private smoke message" not in open_errors.text,
                )
                ack_path = f"/api/v1/system/errors/task/{failure_task_id}/acknowledge"
                acknowledged = api.post(ack_path)
                check("acknowledge recovery item", acknowledged.status_code == 200 and acknowledged.json().get("created") is True, acknowledged.text[:200])
                repeated_ack = api.post(ack_path)
                check("recovery acknowledgement is idempotent", repeated_ack.status_code == 200 and repeated_ack.json().get("created") is False)
                remaining_errors = api.get("/api/v1/system/errors?unacknowledged_only=true")
                check(
                    "acknowledged recovery item leaves open filter",
                    remaining_errors.status_code == 200 and all(item["id"] != failure_task_id for item in remaining_errors.json()["items"]),
                )

            code = api.post("/api/v1/pairing/code").json()["code"]
            check(
                "pair a phone",
                api.post(
                    "/api/v1/pairing/redeem",
                    json={"code": code, "device_name": "Smoke Phone", "platform": "android"},
                ).status_code
                == 201,
            )

            created = api.post("/api/v1/backups", json={"reason": "dashboard"})
            check("create backup", created.status_code == 201, created.text[:200])
            backup = created.json()
            # Regression: the create response used to omit status/verified_at,
            # which made the backups panel render "undefined".
            check("create response has status", "status" in backup)
            check("create response is VERIFIED", backup.get("status") == "VERIFIED")
            check("create response has verified_at", "verified_at" in backup)
            check(
                "verify backup",
                api.post(f"/api/v1/backups/{backup['id']}/verify").json()["verified"] is True,
            )
            listed = api.get("/api/v1/backups").json()["items"][0]
            check(
                "list and create agree on keys",
                {"status", "verified_at"} <= set(listed) and {"status", "verified_at"} <= set(backup),
            )

            refused = api.post(
                "/api/v1/executions",
                json={
                    "project_id": project_id,
                    "workspace_path": str(workspace),
                    "prompt": "hello",
                },
                headers={"Idempotency-Key": "dashboard-smoke-1"},
            )
            check("execution requires approval", refused.status_code == 428, refused.text[:200])
            pending = api.get("/api/v1/approvals?status=PENDING").json()
            check("approval visible to the panel", pending["total"] == 1)

            inbox = api.get("/api/v1/notifications")
            approval_id = pending["items"][0]["id"]
            approval_notice = next(
                (item for item in inbox.json().get("items", []) if item["category"] == "approval" and item["source_id"] == approval_id),
                None,
            )
            check("approval appears in persistent inbox", inbox.status_code == 200 and approval_notice is not None)
            read_notice = api.post(f"/api/v1/notifications/{approval_notice['id']}/read") if approval_notice else None
            check("mark a notification read", read_notice is not None and read_notice.status_code == 200 and bool(read_notice.json()["read_at"]))

            # Exercise generated event notices without placing payload text in
            # the inbox. This uses the same persisted EventService as the API.
            app.state.events.emit(channel="execution", event_type="execution.failed", execution_id="exc_smoke_1", payload={"message": "private smoke text"})
            app.state.events.emit(channel="execution", event_type="execution.interrupted", execution_id="exc_smoke_2", payload={})
            unread = api.get("/api/v1/notifications").json()
            execution_notices = {
                item["source_id"]
                for item in unread["items"]
                if item["category"] == "execution" and item["source_id"] in {"exc_smoke_1", "exc_smoke_2"}
            }
            check("high-signal events become unread notices", execution_notices == {"exc_smoke_1", "exc_smoke_2"})
            read_all = api.post("/api/v1/notifications/read-all")
            check("mark all notifications read", read_all.status_code == 200 and read_all.json()["updated_count"] == unread["unread_count"])
            dismissed = api.post(f"/api/v1/notifications/{unread['items'][0]['id']}/dismiss")
            check("dismiss a notification", dismissed.status_code == 200 and bool(dismissed.json()["dismissed_at"]))

            reminder_due = utc_now() + timedelta(hours=1)
            reminder = api.post(
                "/api/v1/reminders",
                json={"title": "Smoke reminder", "body": "Local delivery", "due_at": reminder_due.isoformat()},
            )
            check("schedule a reminder", reminder.status_code == 201, reminder.text[:200])
            reminder_id = reminder.json()["id"]
            scheduled = api.get("/api/v1/reminders?status=SCHEDULED")
            check("list a scheduled reminder", scheduled.status_code == 200 and any(item["id"] == reminder_id for item in scheduled.json()["items"]))
            cancelled_reminder = api.post(f"/api/v1/reminders/{reminder_id}/cancel")
            check("cancel a scheduled reminder", cancelled_reminder.status_code == 200 and cancelled_reminder.json()["status"] == "CANCELLED")

            due_reminder = api.post(
                "/api/v1/reminders",
                json={"title": "Due smoke reminder", "due_at": (reminder_due + timedelta(hours=1)).isoformat()},
            )
            check("schedule a deliverable reminder", due_reminder.status_code == 201, due_reminder.text[:200])
            if due_reminder.status_code == 201:
                app.state.reminder_service.deliver_due(now=reminder_due + timedelta(hours=2))
                due_notice = api.get("/api/v1/notifications?unread_only=true").json()
                check(
                    "due reminder reaches notification inbox",
                    any(item["category"] == "reminder" and item["source_id"] == due_reminder.json()["id"] for item in due_notice["items"]),
                )

            creator_account = api.post(
                "/api/v1/creator/accounts",
                json={"platform": "OTHER", "display_name": "Smoke account reference", "handle": "@smoke"},
            )
            check("create creator account reference", creator_account.status_code == 201, creator_account.text[:200])
            if creator_account.status_code == 201:
                content_due = utc_now() + timedelta(hours=2)
                creator_content = api.post(
                    "/api/v1/creator/content",
                    json={
                        "account_id": creator_account.json()["id"],
                        "title": "Smoke content plan",
                        "body": "Manual review smoke draft.",
                        "scheduled_at": content_due.isoformat(),
                    },
                )
                check(
                    "creator schedule links a review reminder",
                    creator_content.status_code == 201
                    and creator_content.json().get("status") == "SCHEDULED"
                    and bool(creator_content.json().get("scheduled_reminder_id")),
                    creator_content.text[:200],
                )
                if creator_content.status_code == 201:
                    creator_reminder = api.get(
                        f"/api/v1/reminders/{creator_content.json()['scheduled_reminder_id']}"
                    )
                    check(
                        "creator review reminder persists locally",
                        creator_reminder.status_code == 200
                        and creator_reminder.json().get("status") == "SCHEDULED"
                        and "No automatic publishing" in creator_reminder.json().get("body", ""),
                    )
                    review_request = api.post(
                        f"/api/v1/creator/content/{creator_content.json()['id']}/request-publish-approval"
                    )
                    check(
                        "creator approval is review-only",
                        review_request.status_code == 200
                        and review_request.json().get("external_publish_supported") is False
                        and review_request.json().get("content", {}).get("status") == "AWAITING_APPROVAL",
                        review_request.text[:200],
                    )

            events = api.get("/api/v1/events?since=0").json()
            check("event replay", "items" in events and "latest_seq" in events)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        fake_server.should_exit = True
        fake_thread.join(timeout=5)
        static.shutdown()
        static.server_close()
        shutil.rmtree(runtime, ignore_errors=True)

    print()
    if failures:
        print(f"FAILED ({len(failures)}):")
        for name in failures:
            print("  -", name)
        return 1
    print(f"DASHBOARD SMOKE TEST PASSED ({checks} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

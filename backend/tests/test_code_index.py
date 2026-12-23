"""Bounded, authenticated source-symbol indexing stays project scoped."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def _index(client: TestClient, project_id: str, root: Path):
    return client.post(
        f"/api/v1/projects/{project_id}/code-index/index",
        json={"workspace_path": str(root)},
    )


def test_indexes_python_and_typescript_symbols_without_returning_source(
    client: TestClient, project: dict, workspace: Path
) -> None:
    source = workspace / "src"
    source.mkdir()
    (source / "worker.py").write_text(
        "class Worker:\n    def run(self):\n        return True\n\nasync def start_worker():\n    return Worker()\n",
        encoding="utf-8",
    )
    (source / "worker.ts").write_text(
        "export interface WorkItem {}\nexport type WorkId = string;\n"
        "export class Runner {}\nexport const createRunner = () => new Runner();\n"
        "export function startRunner() {}\n",
        encoding="utf-8",
    )
    (source / "password_token.py").write_text("class HiddenCredential:\n    pass\n", encoding="utf-8")
    dependencies = workspace / "node_modules"
    dependencies.mkdir()
    (dependencies / "dependency.ts").write_text("export class Dependency {}\n", encoding="utf-8")
    credentials = workspace / "access_tokens"
    credentials.mkdir()
    (credentials / "handlers.py").write_text("class TokenHandler:\n    pass\n", encoding="utf-8")

    indexed = _index(client, project["id"], workspace)
    assert indexed.status_code == 200, indexed.text
    assert indexed.json()["indexed_count"] == 2
    assert indexed.json()["symbol_count"] == 8
    assert indexed.json()["skipped_count"] >= 2

    listing = client.get(f"/api/v1/projects/{project['id']}/code-index")
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    rows = listing.json()["items"]
    assert {item["relative_path"] for item in rows} == {"src/worker.py", "src/worker.ts"}
    assert all("workspace_path" not in item for item in rows)
    assert all("source" not in item for item in rows)

    python_file = next(item for item in rows if item["relative_path"] == "src/worker.py")
    detail = client.get(f"/api/v1/projects/{project['id']}/code-index/{python_file['id']}")
    assert detail.status_code == 200
    assert {(item["name"], item["kind"]) for item in detail.json()["symbols"]} == {
        ("Worker", "class"), ("run", "method"), ("start_worker", "function"),
    }
    assert "return True" not in detail.text

    found = client.get(f"/api/v1/projects/{project['id']}/code-index/search", params={"query": "createRunner"})
    assert found.status_code == 200
    assert found.json()["count"] == 1
    assert found.json()["items"][0]["relative_path"] == "src/worker.ts"


def test_code_index_is_idempotent_updates_symbols_and_marks_removed_files_stale(
    client: TestClient, project: dict, workspace: Path
) -> None:
    root = workspace / "project"
    root.mkdir()
    python_file = root / "module.py"
    typescript_file = root / "module.ts"
    python_file.write_text("def first_name():\n    return 1\n", encoding="utf-8")
    typescript_file.write_text("export function oldName() {}\n", encoding="utf-8")

    first = _index(client, project["id"], root)
    assert first.status_code == 200, first.text
    repeated = _index(client, project["id"], root)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["indexed_count"] == 0
    assert repeated.json()["unchanged_count"] == 2

    python_file.write_text("def revised_name():\n    return 2\n", encoding="utf-8")
    typescript_file.unlink()
    (root / "module.js").write_text("export const arrowName = () => 3;\n", encoding="utf-8")
    changed = _index(client, project["id"], root)
    assert changed.status_code == 200, changed.text
    assert changed.json()["indexed_count"] == 2
    assert changed.json()["unchanged_count"] == 0
    current = client.get(f"/api/v1/projects/{project['id']}/code-index").json()["items"]
    assert {item["relative_path"] for item in current} == {"module.py", "module.js"}
    assert client.get(
        f"/api/v1/projects/{project['id']}/code-index/search", params={"query": "oldName"}
    ).json()["items"] == []
    assert client.get(
        f"/api/v1/projects/{project['id']}/code-index/search", params={"query": "revised_name"}
    ).json()["count"] == 1


def test_code_index_enforces_auth_workspace_binding_and_project_isolation(
    client: TestClient, anon_client: TestClient, project: dict, workspace: Path
) -> None:
    outside = workspace.parent / "outside-code"
    outside.mkdir()
    forbidden_path = _index(client, project["id"], outside)
    assert forbidden_path.status_code == 400
    assert forbidden_path.json()["error"]["code"] == "PATH_NOT_ALLOWED"
    assert str(workspace.parent) not in forbidden_path.text

    project_root = workspace / "bound-code"
    other_root = workspace / "other-code"
    project_root.mkdir()
    other_root.mkdir()
    bound = client.post(
        "/api/v1/projects", json={"name": "Bound code project", "local_path": str(project_root)}
    ).json()
    mismatch = _index(client, bound["id"], other_root)
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "PROJECT_WORKSPACE_MISMATCH"

    authorization = anon_client.headers.pop("Authorization", None)
    try:
        unauthenticated = anon_client.post(
            f"/api/v1/projects/{project['id']}/code-index/index",
            json={"workspace_path": str(workspace)},
        )
        assert unauthenticated.status_code == 401
    finally:
        if authorization is not None:
            anon_client.headers["Authorization"] = authorization

    second_project = client.post("/api/v1/projects", json={"name": "Isolated code project"}).json()
    assert client.get(
        f"/api/v1/projects/{second_project['id']}/code-index/search", params={"query": "Worker"}
    ).json()["items"] == []


def test_javascript_symbol_names_are_bounded() -> None:
    from app.api.routes.code_index import _javascript_symbols

    assert _javascript_symbols("export function " + "A" * 161 + "() {}\n") == []


def test_indexes_go_rust_java_and_csharp_declarations_without_source(
    client: TestClient, project: dict, workspace: Path
) -> None:
    root = workspace / "polyglot"
    root.mkdir()
    (root / "server.go").write_text(
        "package main\n"
        "type Server struct {}\n"
        "type Handler interface {}\n"
        "func (s *Server) Start() {}\n"
        "func Build() {}\n",
        encoding="utf-8",
    )
    (root / "engine.rs").write_text(
        "pub struct Engine {}\n"
        "pub trait Worker {}\n"
        "pub enum Mode { Ready }\n"
        "pub async fn launch() {}\n",
        encoding="utf-8",
    )
    (root / "service.java").write_text(
        "public class Service {}\n"
        "public interface Store {}\n"
        "public enum State { READY }\n"
        "public void save() {}\n",
        encoding="utf-8",
    )
    (root / "service.cs").write_text(
        "public class ApiHost {}\n"
        "public interface IRunner {}\n"
        "public enum Status { Ready }\n"
        "public async Task RunAsync() {}\n",
        encoding="utf-8",
    )

    indexed = _index(client, project["id"], root)
    assert indexed.status_code == 200, indexed.text
    assert indexed.json()["indexed_count"] == 4
    assert indexed.json()["symbol_count"] == 16

    rows = client.get(f"/api/v1/projects/{project['id']}/code-index").json()["items"]
    assert {item["relative_path"]: item["language"] for item in rows} == {
        "server.go": "go",
        "engine.rs": "rust",
        "service.java": "java",
        "service.cs": "csharp",
    }
    symbols = {}
    for item in rows:
        detail = client.get(
            f"/api/v1/projects/{project['id']}/code-index/{item['id']}"
        ).json()
        symbols[item["relative_path"]] = {
            (symbol["name"], symbol["kind"]) for symbol in detail["symbols"]
        }
    assert ("Start", "method") in symbols["server.go"]
    assert ("Build", "function") in symbols["server.go"]
    assert ("Engine", "class") in symbols["engine.rs"]
    assert ("Worker", "interface") in symbols["engine.rs"]
    assert ("launch", "function") in symbols["engine.rs"]
    assert ("Service", "class") in symbols["service.java"]
    assert ("save", "method") in symbols["service.java"]
    assert ("ApiHost", "class") in symbols["service.cs"]
    assert ("RunAsync", "method") in symbols["service.cs"]
    assert "public class Service" not in str(rows)

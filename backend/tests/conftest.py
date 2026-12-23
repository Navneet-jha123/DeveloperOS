"""Shared pytest fixtures.

Every test gets an isolated runtime directory so tests never touch the real
database at ``%LOCALAPPDATA%\\DeveloperOS``, and an isolated workspace root so no
test can execute against the real project directory.

Two clients are provided:

* ``client`` — authenticated as the owner. Phase 1 tests were written before
  authentication existed and call the API directly; keeping them working while
  proving the API is genuinely protected is the least invasive honest option.
* ``anon_client`` — no credentials. Used by the tests that must show a route
  rejects unauthenticated callers.

Both wrap the *same* application instance, so state is shared within a test.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Allow ``import app...`` when pytest is run from the repository root.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import Settings  # noqa: E402
from app.core.logging import reset_logging_for_tests  # noqa: E402
from app.main import create_app  # noqa: E402


def build_settings(tmp_path: Path) -> Settings:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return Settings(
        runtime_root=tmp_path / "runtime",
        log_to_file=False,
        log_level="WARNING",
        environment="test",
        # Isolate the allowed execution roots so no test can ever point at the
        # real project directory.
        workspace_roots=[workspace],
        _env_file=None,
    )


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return build_settings(tmp_path)


@pytest.fixture()
def workspace(settings: Settings) -> Path:
    """The single allowed execution root for this test."""
    return settings.workspace_roots[0]


@pytest.fixture()
def anon_client(settings: Settings) -> Iterator[TestClient]:
    """An unauthenticated client over the real application."""
    reset_logging_for_tests()
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def client(anon_client: TestClient, settings: Settings) -> Iterator[TestClient]:
    """A client that logs in as the owner before the test body runs."""
    path = settings.runtime_root / "secrets" / "bootstrap.txt"
    assert path.exists(), "the bootstrap credentials file must exist after startup"
    password = path.read_text(encoding="utf-8").split("password: ")[1].strip()

    response = anon_client.post(
        "/api/v1/auth/login", json={"username": "owner", "password": password}
    )
    assert response.status_code == 200, response.text
    anon_client.headers["Authorization"] = f"Bearer {response.json()['token']}"
    yield anon_client


@pytest.fixture()
def bootstrap_password(settings: Settings, client: TestClient) -> str:
    """The one-time password written on first start."""
    path = settings.runtime_root / "secrets" / "bootstrap.txt"
    return path.read_text(encoding="utf-8").split("password: ")[1].strip()


@pytest.fixture()
def auth_headers(client: TestClient) -> dict[str, str]:
    """Bearer headers for the owner account."""
    return {"Authorization": client.headers["Authorization"]}


@pytest.fixture()
def project(client: TestClient) -> dict:
    response = client.post(
        "/api/v1/projects",
        json={"name": "Developer OS", "description": "Platform project"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def task(client: TestClient, project: dict) -> dict:
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "Draft the foundation", "priority": "HIGH"},
    )
    assert response.status_code == 201, response.text
    return response.json()

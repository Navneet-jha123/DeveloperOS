"""Authentication, device pairing and revocation through the real API.

The ``client`` fixture is already authenticated, so tests that check rejection
use ``anon_client`` explicitly. That keeps "who is allowed" unambiguous.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings


@pytest.fixture()
def token(client: TestClient) -> str:
    return client.headers["Authorization"].split(" ", 1)[1]


class TestBootstrap:
    def test_bootstrap_file_is_created_outside_dropbox(
        self, client: TestClient, settings: Settings
    ) -> None:
        # The file is written during application startup, so the client fixture
        # (which enters the lifespan) must be requested.
        server = settings.runtime_root / "secrets" / "bootstrap.txt"
        assert server.exists()
        body = server.read_text(encoding="utf-8")
        assert "username: owner" in body
        assert "Delete this file after your first login" in body

    def test_only_one_owner_is_created(self, settings: Settings, client: TestClient) -> None:
        rows = client.app.state.db.fetch_all("SELECT COUNT(*) AS n FROM users")
        assert int(rows[0]["n"]) == 1

    def test_password_is_not_stored_in_plaintext(
        self, client: TestClient, bootstrap_password: str
    ) -> None:
        row = client.app.state.db.fetch_one("SELECT password_hash FROM users")
        assert bootstrap_password not in row["password_hash"]
        assert row["password_hash"].startswith("scrypt$")


class TestLogin:
    def test_valid_login_returns_token(self, token: str) -> None:
        assert token.startswith("devos_")

    def test_wrong_password_rejected(
        self, anon_client: TestClient, bootstrap_password: str
    ) -> None:
        response = anon_client.post(
            "/api/v1/auth/login",
            json={"username": "owner", "password": bootstrap_password + "x"},
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"

    def test_unknown_user_gives_same_error(self, anon_client: TestClient) -> None:
        response = anon_client.post(
            "/api/v1/auth/login", json={"username": "nobody", "password": "whatever"}
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"

    def test_account_locks_after_repeated_failures(
        self, anon_client: TestClient, bootstrap_password: str
    ) -> None:
        for _ in range(5):
            anon_client.post(
                "/api/v1/auth/login",
                json={"username": "owner", "password": "wrong-password"},
            )
        # Even the correct password is now refused.
        response = anon_client.post(
            "/api/v1/auth/login",
            json={"username": "owner", "password": bootstrap_password},
        )
        assert response.status_code == 423
        assert response.json()["error"]["code"] == "ACCOUNT_LOCKED"

    def test_me_requires_a_token(self, anon_client: TestClient) -> None:
        assert anon_client.get("/api/v1/auth/me").status_code == 401

    def test_me_rejects_garbage_token(self, anon_client: TestClient) -> None:
        response = anon_client.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-real-token"}
        )
        assert response.status_code == 401

    def test_me_identifies_the_owner(self, client: TestClient) -> None:
        body = client.get("/api/v1/auth/me").json()
        assert body["user"]["username"] == "owner"
        assert body["user"]["role"] == "owner"
        assert body["is_device"] is False
        assert "password_hash" not in body["user"]

    def test_logout_revokes_the_token(
        self, anon_client: TestClient, token: str
    ) -> None:
        headers = {"Authorization": f"Bearer {token}"}
        assert anon_client.post("/api/v1/auth/logout", headers=headers).status_code == 204
        assert anon_client.get("/api/v1/auth/me", headers=headers).status_code == 401


class TestProtectedRoutes:
    """Phase 1 routes are now behind authentication."""

    @pytest.mark.parametrize(
        "method,path",
        [
            ("get", "/api/v1/projects"),
            ("get", "/api/v1/tasks"),
            ("get", "/api/v1/approvals"),
            ("get", "/api/v1/devices"),
            ("get", "/api/v1/executions"),
            ("post", "/api/v1/executions/execution_1/sync"),
            ("get", "/api/v1/opencode/status"),
            ("get", "/api/v1/opencode/providers/models"),
            ("get", "/api/v1/opencode/agents"),
            ("get", "/api/v1/quality/profiles"),
            ("get", "/api/v1/quality/report"),
            ("get", "/api/v1/search?q=valid"),
            ("get", "/api/v1/releases"),
            ("get", "/api/v1/opportunities"),
            ("get", "/api/v1/creator/accounts"),
            ("get", "/api/v1/creator/content"),
            ("get", "/api/v1/system/resources"),
            ("get", "/api/v1/system/errors"),
            ("get", "/api/v1/system/priorities/today"),
            ("post", "/api/v1/system/errors/task/task_missing/acknowledge"),
            ("get", "/api/v1/notifications"),
            ("get", "/api/v1/notifications/unread-count"),
            ("post", "/api/v1/notifications/read-all"),
            ("get", "/api/v1/reminders"),
            ("post", "/api/v1/reminders"),
            ("post", "/api/v1/reminders/rem_missing/cancel"),
            ("get", "/api/v1/learning/revisions"),
            ("get", "/api/v1/learning/assessments"),
            ("post", "/api/v1/learning/assessments/assess_1/schedule-review"),
            ("get", "/api/v1/plans/plan_1/progress"),
            ("post", "/api/v1/learning/steps/step_1/task"),
            ("get", "/api/v1/agent/status"),
            ("get", "/api/v1/agent/settings"),
            ("patch", "/api/v1/agent/settings"),
            ("get", "/api/v1/agent/workflows"),
            ("get", "/api/v1/events"),
            ("get", "/api/v1/backups"),
        ],
    )
    def test_requires_authentication(
        self, anon_client: TestClient, method: str, path: str
    ) -> None:
        response = getattr(anon_client, method)(path)
        assert response.status_code == 401, f"{path} was reachable without a token"

    def test_liveness_probe_stays_public(self, anon_client: TestClient) -> None:
        """Health stays public so a phone can test connectivity before pairing."""
        assert anon_client.get("/api/v1/agent/health").status_code == 200
        assert anon_client.get("/api/v1/health").status_code == 200


class TestPairing:
    def test_full_pairing_flow(self, client: TestClient, auth_headers: dict) -> None:
        created = client.post("/api/v1/pairing/code", headers=auth_headers)
        assert created.status_code == 200, created.text
        code = created.json()["code"]
        assert len(code) == 9

        redeemed = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "Pixel", "platform": "android"},
        )
        assert redeemed.status_code == 201, redeemed.text
        body = redeemed.json()
        assert body["token"].startswith("devd_")
        assert body["device"]["name"] == "Pixel"
        assert body["device"]["platform"] == "android"
        assert body["device"]["status"] == "ACTIVE"

        # The device token authenticates as a device, not as a laptop session.
        me = client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['token']}"}
        )
        assert me.status_code == 200
        assert me.json()["is_device"] is True
        assert me.json()["device_id"] == body["device"]["id"]

    def test_pairing_code_is_single_use(self, client: TestClient, auth_headers: dict) -> None:
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        first = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "First", "platform": "android"},
        )
        assert first.status_code == 201

        second = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "Second", "platform": "android"},
        )
        assert second.status_code == 400
        assert second.json()["error"]["code"] == "PAIRING_CODE_INVALID"

    def test_pairing_code_is_case_insensitive(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        redeemed = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code.lower(), "device_name": "Phone", "platform": "android"},
        )
        assert redeemed.status_code == 201

    def test_new_code_cancels_the_previous_one(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        first = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        client.post("/api/v1/pairing/code", headers=auth_headers)
        response = client.post(
            "/api/v1/pairing/redeem",
            json={"code": first, "device_name": "Stale", "platform": "android"},
        )
        assert response.status_code == 400

    def test_unknown_code_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/pairing/redeem",
            json={"code": "ZZZZ-ZZZZ", "device_name": "X", "platform": "android"},
        )
        assert response.status_code == 400

    def test_expired_code_rejected(self, settings: Settings, client: TestClient, auth_headers: dict) -> None:
        # Mint a code that is already expired by manipulating the clock window.
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        client.app.state.db.execute(
            "UPDATE pairing_codes SET expires_at = '2000-01-01T00:00:00.000+00:00'"
        )
        response = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "Late", "platform": "android"},
        )
        assert response.status_code == 400
        assert "expired" in response.json()["error"]["message"].lower()


class TestDeviceRevocation:
    def _pair(self, client: TestClient, headers: dict, name: str = "Phone") -> dict:
        code = client.post("/api/v1/pairing/code", headers=headers).json()["code"]
        return client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": name, "platform": "android"},
        ).json()

    def test_list_devices(self, client: TestClient, auth_headers: dict) -> None:
        self._pair(client, auth_headers, "Pixel")
        devices = client.get("/api/v1/devices", headers=auth_headers).json()
        assert [d["name"] for d in devices] == ["Pixel"]
        assert "token_hash" not in devices[0]

    def test_revoked_device_token_stops_working(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        paired = self._pair(client, auth_headers)
        device_token = paired["token"]
        device_id = paired["device"]["id"]
        device_headers = {"Authorization": f"Bearer {device_token}"}

        assert client.get("/api/v1/auth/me", headers=device_headers).status_code == 200

        revoked = client.delete(f"/api/v1/devices/{device_id}", headers=auth_headers)
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "REVOKED"

        # The device's existing bearer token is now dead, not merely flagged.
        after = client.get("/api/v1/auth/me", headers=device_headers)
        assert after.status_code == 401

    def test_revoking_twice_conflicts(self, client: TestClient, auth_headers: dict) -> None:
        device_id = self._pair(client, auth_headers)["device"]["id"]
        client.delete(f"/api/v1/devices/{device_id}", headers=auth_headers)
        again = client.delete(f"/api/v1/devices/{device_id}", headers=auth_headers)
        assert again.status_code == 409

    def test_redeem_ignores_an_authorization_header(self, client: TestClient, auth_headers: dict) -> None:
        """Redeem is unauthenticated by design: the code *is* the credential.

        A revoked device's leftover token must neither help nor block a fresh
        code. It is simply not consulted, so redemption depends only on whether
        the code itself is valid.
        """
        paired = self._pair(client, auth_headers)
        client.delete(f"/api/v1/devices/{paired['device']['id']}", headers=auth_headers)
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        response = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "New", "platform": "android"},
            headers={"Authorization": f"Bearer {paired['token']}"},
        )
        assert response.status_code == 201

    def test_expired_code_is_rejected(self, client: TestClient, auth_headers: dict) -> None:
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        client.app.state.db.execute(
            "UPDATE pairing_codes SET expires_at = '2000-01-01T00:00:00.000+00:00'"
        )
        response = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "Late", "platform": "android"},
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "PAIRING_CODE_INVALID"


class TestDeviceSessionsCannotManageDevices:
    """A paired phone must never be able to widen or break the account.

    If a phone could mint pairing codes it could pair a second device the owner
    never saw; if it could revoke siblings it could lock the owner out of their
    own laptop. Both are laptop-only.
    """

    def _device_headers(self, client: TestClient, auth_headers: dict) -> dict[str, str]:
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        paired = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "Phone", "platform": "android"},
        ).json()
        return {"Authorization": f"Bearer {paired['token']}"}

    def test_device_cannot_mint_a_pairing_code(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        device = self._device_headers(client, auth_headers)
        response = client.post("/api/v1/pairing/code", headers=device)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "DEVICE_SESSION_FORBIDDEN"

    def test_device_cannot_list_devices(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        device = self._device_headers(client, auth_headers)
        assert client.get("/api/v1/devices", headers=device).status_code == 403

    def test_device_cannot_revoke_the_laptop(self, client: TestClient, auth_headers: dict) -> None:
        code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
        paired = client.post(
            "/api/v1/pairing/redeem",
            json={"code": code, "device_name": "Phone", "platform": "android"},
        ).json()
        device = {"Authorization": f"Bearer {paired['token']}"}

        # Find the laptop's own session id and try to revoke it as a device.
        laptop_session = client.get("/api/v1/auth/me", headers=auth_headers).json()["session_id"]
        response = client.delete(f"/api/v1/devices/{laptop_session}", headers=device)
        assert response.status_code == 403

        # The laptop session is still alive.
        assert client.get("/api/v1/auth/me", headers=auth_headers).status_code == 200

    def test_device_may_still_do_real_work(
        self, client: TestClient, auth_headers: dict, project: dict
    ) -> None:
        """The guard is narrow: a phone can still read state and cancel."""
        device = self._device_headers(client, auth_headers)
        assert client.get("/api/v1/projects", headers=device).status_code == 200
        assert client.get("/api/v1/tasks", headers=device).status_code == 200
        assert client.get("/api/v1/approvals", headers=device).status_code == 200
        assert client.get("/api/v1/agent/status", headers=device).status_code == 200
        assert client.get("/api/v1/agent/settings", headers=device).status_code == 200
        restricted = client.patch("/api/v1/agent/settings", headers=device, json={"max_concurrency": 2})
        assert restricted.status_code == 403
        assert restricted.json()["error"]["code"] == "DEVICE_SESSION_FORBIDDEN"

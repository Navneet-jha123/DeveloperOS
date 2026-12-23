"""Permission classification and operation-bound approval fingerprinting."""

from __future__ import annotations

import pytest

from app.security.permissions import (
    ApprovalRequiredError,
    PermissionDeniedError,
    Risk,
    assert_permitted,
    classify,
    operation_fingerprint,
    requires_approval,
)


class TestClassification:
    def test_read_only_operations_auto_allowed(self) -> None:
        for operation in (
            "opencode.session.list",
            "opencode.session.get",
            "opencode.status",
            "task.read",
        ):
            assert not requires_approval(operation), operation

    def test_destructive_operations_classified(self) -> None:
        assert classify("filesystem.delete") is Risk.CRITICAL
        assert classify("git.push") is Risk.CRITICAL
        assert classify("backup.restore") is Risk.CRITICAL
        assert classify("filesystem.write") is Risk.HIGH

    def test_unknown_operation_defaults_to_medium_and_requires_approval(self) -> None:
        assert classify("totally.unknown.operation") is Risk.MEDIUM
        assert requires_approval("totally.unknown.operation")

    def test_prompt_submission_requires_approval(self) -> None:
        assert requires_approval("opencode.prompt.submit")


class TestFingerprint:
    def test_fingerprint_is_deterministic(self) -> None:
        params = {"b": 2, "a": 1}
        assert operation_fingerprint("op", params) == operation_fingerprint("op", params)

    def test_key_order_does_not_matter(self) -> None:
        assert operation_fingerprint("op", {"a": 1, "b": 2}) == operation_fingerprint(
            "op", {"b": 2, "a": 1}
        )

    def test_value_change_changes_fingerprint(self) -> None:
        base = {"workspace_path": "C:\\work"}
        changed = {"workspace_path": "C:\\work\\other"}
        assert operation_fingerprint("op", base) != operation_fingerprint("op", changed)

    def test_operation_name_is_bound(self) -> None:
        params = {"a": 1}
        assert operation_fingerprint("op.one", params) != operation_fingerprint(
            "op.two", params
        )


class TestAssertPermitted:
    def test_auto_allowed_operation_passes_without_approval(self) -> None:
        assert_permitted("opencode.status", {}, approval_fingerprint=None)

    def test_missing_approval_raises(self) -> None:
        with pytest.raises(ApprovalRequiredError) as excinfo:
            assert_permitted("filesystem.write", {"path": "x"}, approval_fingerprint=None)
        assert excinfo.value.status_code == 428

    def test_matching_approval_passes(self) -> None:
        params = {"path": "x"}
        fingerprint = operation_fingerprint("filesystem.write", params)
        assert_permitted("filesystem.write", params, approval_fingerprint=fingerprint)

    def test_modified_parameters_are_denied(self) -> None:
        """The core guarantee: an approval cannot authorise a changed operation."""
        approved = operation_fingerprint("filesystem.write", {"path": "x"})
        with pytest.raises(PermissionDeniedError):
            assert_permitted(
                "filesystem.write", {"path": "y"}, approval_fingerprint=approved
            )

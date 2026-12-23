"""Security primitive tests: password hashing, tokens and path validation."""

from __future__ import annotations

import pytest

from app.core.errors import AppError
from app.security.passwords import hash_password, needs_rehash, verify_password
from app.security.paths import PathViolationError, is_within, resolve_within
from app.security.tokens import (
    hash_pairing_code,
    hash_secret,
    new_device_token,
    new_pairing_code,
    new_session_token,
    normalise_pairing_code,
    token_preview,
)


class TestPasswordHashing:
    def test_hash_is_verifiable(self) -> None:
        encoded = hash_password("correct horse battery staple")
        assert verify_password("correct horse battery staple", encoded)

    def test_wrong_password_rejected(self) -> None:
        encoded = hash_password("s3cret")
        assert not verify_password("s3cret ", encoded)
        assert not verify_password("", encoded)

    def test_hashes_are_salted(self) -> None:
        first = hash_password("same")
        second = hash_password("same")
        assert first != second  # random salt per hash
        assert verify_password("same", first)
        assert verify_password("same", second)

    def test_format_is_documented(self) -> None:
        encoded = hash_password("x")
        scheme, n, r, p, salt, digest = encoded.split("$")
        assert scheme == "scrypt"
        assert (int(n), int(r), int(p)) == (2**14, 8, 1)
        assert salt and digest

    def test_malformed_hash_never_raises(self) -> None:
        for broken in ("", "nonsense", "scrypt$bad", "bcrypt$1$2$3$a$b"):
            assert not verify_password("x", broken)

    def test_needs_rehash(self) -> None:
        assert not needs_rehash(hash_password("x"))
        assert needs_rehash("scrypt$1024$8$1$aa$bb")  # weaker parameter
        assert needs_rehash("garbage")


class TestTokens:
    def test_session_token_round_trip(self) -> None:
        plaintext, digest = new_session_token()
        assert plaintext.startswith("devos_")
        assert len(plaintext) > 30
        assert digest != plaintext
        assert hash_secret(plaintext) == digest

    def test_device_token_prefix(self) -> None:
        plaintext, digest = new_device_token()
        assert plaintext.startswith("devd_")
        assert hash_secret(plaintext) == digest

    def test_tokens_are_unique(self) -> None:
        tokens = {new_session_token()[0] for _ in range(200)}
        assert len(tokens) == 200

    def test_pairing_code_shape(self) -> None:
        code = new_pairing_code()
        assert len(code) == 9
        assert code[4] == "-"
        raw = code.replace("-", "")
        # Ambiguous glyphs must never appear in a code read off a screen.
        assert not (set(raw) & set("O1IL0"))

    def test_pairing_code_normalisation(self) -> None:
        assert normalise_pairing_code("abcd-efgh") == "ABCDEFGH"
        assert hash_pairing_code("ABCD-EFGH") == hash_pairing_code("abcdefgh")

    def test_preview_is_short_and_non_secret(self) -> None:
        plaintext, digest = new_session_token()
        preview = token_preview(digest)
        assert len(preview) == 12
        assert preview in digest
        assert plaintext not in preview


class TestPathValidation:
    def test_path_inside_root_accepted(self, tmp_path) -> None:
        root = tmp_path / "workspace"
        root.mkdir()
        target = root / "src" / "main.py"
        target.parent.mkdir()
        target.write_text("x")
        assert resolve_within(target, [str(root)]) == target.resolve()

    def test_root_itself_accepted(self, tmp_path) -> None:
        root = tmp_path / "workspace"
        root.mkdir()
        assert resolve_within(root, [str(root)]) == root.resolve()

    def test_traversal_rejected(self, tmp_path) -> None:
        root = tmp_path / "workspace"
        root.mkdir()
        escape = root / ".." / "outside.txt"
        with pytest.raises(PathViolationError):
            resolve_within(escape, [str(root)])

    def test_sibling_prefix_rejected(self, tmp_path) -> None:
        # "workspace-evil" must not be accepted just because it starts with
        # "workspace". This is the classic prefix-matching bug.
        root = tmp_path / "work"
        root.mkdir()
        sibling = tmp_path / "work-evil"
        sibling.mkdir()
        assert not is_within(sibling / "x.txt", [str(root)])

    def test_no_roots_configured_rejected(self, tmp_path) -> None:
        with pytest.raises(PathViolationError):
            resolve_within(tmp_path, [])

    def test_error_is_an_app_error(self, tmp_path) -> None:
        with pytest.raises(AppError) as excinfo:
            resolve_within(tmp_path / "x", [])
        assert excinfo.value.status_code == 400
        assert excinfo.value.code == "PATH_NOT_ALLOWED"

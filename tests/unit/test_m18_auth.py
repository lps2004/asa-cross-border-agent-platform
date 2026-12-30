# -*- coding: utf-8 -*-
"""M18 unit tests: PBKDF2 passwords, HS256 access tokens, auth mode/production guard."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain.errors import AppError, ErrorCode
from app.identity.auth import (
    decode_access_token, hash_password, issue_access_token, validate_auth_settings, verify_password,
)

SECRET = "s" * 40


def test_password_hash_is_salted_and_verifies():
    encoded = hash_password("asa-demo-pass", iterations=1000)
    assert encoded.startswith("pbkdf2_sha256$1000$")
    assert verify_password("asa-demo-pass", encoded)
    assert not verify_password("wrong-pass", encoded)
    assert not verify_password("asa-demo-pass", "not-a-valid-hash")
    other = hash_password("asa-demo-pass", iterations=1000)
    assert other != encoded  # random salt


def test_access_token_round_trip_and_claims():
    now = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
    token = issue_access_token(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        secret=SECRET, ttl_s=900, now=now,
    )
    claims = decode_access_token(token, secret=SECRET, now=now + timedelta(seconds=10))
    assert claims["sub"] == "U-2001"
    assert claims["tenant_id"] == "TNT-000001"
    assert claims["env_id"] == "ENV-000001"
    assert claims["exp"] - claims["iat"] == 900
    assert claims["typ"] == "access"


def test_access_token_rejects_expired_and_tampered():
    now = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
    token = issue_access_token(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        secret=SECRET, ttl_s=60, now=now,
    )
    with pytest.raises(AppError) as exc:
        decode_access_token(token, secret=SECRET, now=now + timedelta(seconds=61))
    assert exc.value.code == ErrorCode.UNAUTHORIZED
    with pytest.raises(AppError):
        decode_access_token(token + "x", secret=SECRET, now=now + timedelta(seconds=1))
    with pytest.raises(AppError):
        decode_access_token(token, secret="other" * 10, now=now + timedelta(seconds=1))


def test_auth_settings_dev_default_and_production_guard(monkeypatch):
    monkeypatch.delenv("ASA_AUTH_MODE", raising=False)
    monkeypatch.delenv("ASA_ENV", raising=False)
    monkeypatch.delenv("ASA_APP_ENV", raising=False)
    validate_auth_settings()  # dev default valid without secret

    monkeypatch.setenv("ASA_AUTH_MODE", "jwt")
    monkeypatch.delenv("ASA_JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        validate_auth_settings()
    monkeypatch.setenv("ASA_JWT_SECRET", SECRET)
    validate_auth_settings()

    monkeypatch.setenv("ASA_AUTH_MODE", "dev")
    monkeypatch.setenv("ASA_ENV", "production")
    with pytest.raises(RuntimeError):
        validate_auth_settings()
    monkeypatch.setenv("ASA_AUTH_MODE", "jwt")
    monkeypatch.setenv("ASA_JWT_SECRET", SECRET)
    validate_auth_settings()

    monkeypatch.setenv("ASA_AUTH_MODE", "invalid")
    with pytest.raises(RuntimeError):
        validate_auth_settings()

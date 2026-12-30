# -*- coding: utf-8 -*-
"""M18 authentication: PBKDF2 credentials, HS256 access tokens and rotating refresh tokens.

Access tokens are short-lived (15 min) and kept in browser memory only. Refresh tokens are
256-bit random secrets whose SHA-256 hash is stored; the raw value lives only in an
HttpOnly/SameSite=Strict cookie scoped to /api/v1/auth.  Rotation reuses one family id and
replaying a rotated/revoked token revokes the whole family.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.identity.models import Principal
from app.identity.service import IdentityService
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, now_db, sha256_hex
from scripts import _env

AUTH_MODES = {"dev", "jwt"}
DEFAULT_ACCESS_TTL_S = 900
DEFAULT_REFRESH_TTL_S = 7 * 24 * 3600
DEFAULT_MAX_FAILURES = 5
DEFAULT_LOCK_SECONDS = 300
DEFAULT_ATTEMPT_WINDOW_S = 900
DEFAULT_PBKDF2_ITERATIONS = 120_000
REFRESH_COOKIE = "asa_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"
DEMO_PASSWORD = "asa-demo-pass"
DEMO_CREDENTIAL_USERS = (
    "U-2001", "A-01", "U-1005", "U-1001", "U-1003", "U-2002", "U-3001", "U-3004",
)


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        return max(minimum, int(raw)) if raw else default
    except ValueError:
        return default


def auth_mode() -> str:
    _env.load_env()
    mode = (os.environ.get("ASA_AUTH_MODE") or "dev").strip().lower()
    if mode not in AUTH_MODES:
        raise RuntimeError(f"ASA_AUTH_MODE must be one of {sorted(AUTH_MODES)}")
    return mode


def is_production() -> bool:
    _env.load_env()
    return (os.environ.get("ASA_ENV") or os.environ.get("ASA_APP_ENV") or "").strip().lower() in {
        "prod", "production",
    }


def jwt_secret() -> str:
    _env.load_env()
    return (os.environ.get("ASA_JWT_SECRET") or "").strip()


def validate_auth_settings() -> None:
    mode = auth_mode()
    if is_production() and mode != "jwt":
        raise RuntimeError("ASA_AUTH_MODE must be jwt in production")
    if mode == "jwt" and len(jwt_secret()) < 32:
        raise RuntimeError("ASA_JWT_SECRET must be at least 32 characters in jwt mode")


def auth_config() -> dict[str, Any]:
    mode = auth_mode()
    return {
        "mode": mode,
        "production": is_production(),
        "password_login": mode == "jwt",
        "refresh_cookie": REFRESH_COOKIE,
        "access_ttl_s": _env_int("ASA_AUTH_ACCESS_TTL_S", DEFAULT_ACCESS_TTL_S),
    }


# ------------------------------------------------------------------ passwords
def hash_password(password: str, *, salt: bytes | None = None, iterations: int | None = None) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("password must be non-empty")
    n = iterations or _env_int("ASA_PBKDF2_ITERATIONS", DEFAULT_PBKDF2_ITERATIONS, minimum=1000)
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, n)
    return f"pbkdf2_sha256${n}${salt_bytes.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    if not isinstance(password, str) or not isinstance(encoded, str):
        return False
    parts = encoded.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        n = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except (ValueError, TypeError):
        return False
    if n < 1000 or not salt or not expected:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, n)
    return hmac.compare_digest(actual, expected)


# ------------------------------------------------------------------ JWT (HS256)
def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def issue_access_token(
    *, tenant_id: str, env_id: str, user_id: str, secret: str | None = None,
    ttl_s: int | None = None, now: datetime | None = None,
) -> str:
    key = (secret if secret is not None else jwt_secret()).encode("utf-8")
    if len(key) < 32:
        raise RuntimeError("ASA_JWT_SECRET must be at least 32 characters")
    ttl = ttl_s if ttl_s is not None else _env_int("ASA_AUTH_ACCESS_TTL_S", DEFAULT_ACCESS_TTL_S)
    issued = now or datetime.now(timezone.utc)
    if issued.tzinfo is None:
        issued = issued.replace(tzinfo=timezone.utc)
    payload = {
        "sub": user_id, "tenant_id": tenant_id, "env_id": env_id,
        "iat": int(issued.timestamp()), "exp": int(issued.timestamp()) + int(ttl),
        "jti": uuid.uuid4().hex[:16], "typ": "access",
    }
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = f"{_b64url_encode(canonical_json(header).encode())}.{_b64url_encode(canonical_json(payload).encode())}"
    sig = hmac.new(key, signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url_encode(sig)}"


def decode_access_token(
    token: str, *, secret: str | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
    except (AttributeError, ValueError) as exc:
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token") from exc
    key = (secret if secret is not None else jwt_secret()).encode("utf-8")
    if len(key) < 32:
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token")
    expected = hmac.new(key, f"{header_b64}.{payload_b64}".encode("ascii"), hashlib.sha256).digest()
    try:
        actual = _b64url_decode(sig_b64)
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:  # noqa: BLE001
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token") from exc
    if not hmac.compare_digest(actual, expected):
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token")
    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if payload.get("typ") != "access":
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token")
    if not payload.get("sub") or not payload.get("tenant_id") or not payload.get("env_id"):
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token")
    try:
        exp = int(payload.get("exp") or 0)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.UNAUTHORIZED, "invalid access token") from exc
    if exp <= int(current.timestamp()):
        raise AppError(ErrorCode.UNAUTHORIZED, "access token expired")
    return payload


# ------------------------------------------------------------------ service
def _principal_payload(principal: Principal, env_id: str) -> dict[str, Any]:
    roles = sorted({g.role.value for g in principal.grants})
    warehouse_id = next((g.warehouse_id for g in principal.grants if g.warehouse_id), None)
    return {
        "tenant_id": principal.tenant_id,
        "env_id": env_id,
        "user_id": principal.user_id,
        "display_name": principal.display_name,
        "roles": roles,
        "warehouse_id": warehouse_id,
    }


class AuthService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database
        self.identity = IdentityService(database=database)

    def _conn(self, autocommit: bool = False):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    # ------------------------------------------------------------- helpers
    def _resolve_environment(self, cur, tenant_id: str, env_id: str | None) -> str:
        if env_id:
            cur.execute("SELECT tenant_id FROM environments WHERE env_id=%s", (env_id,))
            row = cur.fetchone()
            if row is None or row["tenant_id"] != tenant_id:
                raise AppError(ErrorCode.FORBIDDEN, "environment not found for tenant")
            return env_id
        cur.execute(
            "SELECT env_id FROM environments WHERE tenant_id=%s ORDER BY env_id LIMIT 1",
            (tenant_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise AppError(ErrorCode.FORBIDDEN, "tenant has no environment")
        return str(row["env_id"])

    @staticmethod
    def _attempt_key(username: str, client_ip: str) -> str:
        return f"{(username or '').strip().lower()[:80]}|{(client_ip or 'unknown')[:64]}"[:160]

    @staticmethod
    def _new_token_id() -> str:
        return f"RFT-{uuid.uuid4().hex[:24]}"

    @staticmethod
    def _new_family_id() -> str:
        return f"FAM-{uuid.uuid4().hex[:24]}"

    def _issue_refresh(
        self, cur, *, tenant_id: str, user_id: str, env_id: str, family_id: str | None,
        now: datetime,
    ) -> tuple[str, str, datetime]:
        raw = secrets.token_urlsafe(32)  # 256 bits
        token_id = self._new_token_id()
        fam = family_id or self._new_family_id()
        expires_at = now + timedelta(seconds=_env_int("ASA_AUTH_REFRESH_TTL_S", DEFAULT_REFRESH_TTL_S))
        cur.execute(
            "INSERT INTO auth_refresh_tokens (token_id, family_id, tenant_id, user_id, env_id, "
            " token_hash, status, expires_at, created_at) VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE',%s,%s)",
            (token_id, fam, tenant_id, user_id, env_id, sha256_hex(raw), expires_at, now),
        )
        return token_id, raw, expires_at

    def _access_response(
        self, principal: Principal, env_id: str, *, refresh_token: str | None = None,
        refresh_expires_at: datetime | None = None,
    ) -> dict[str, Any]:
        ttl = _env_int("ASA_AUTH_ACCESS_TTL_S", DEFAULT_ACCESS_TTL_S)
        token = issue_access_token(
            tenant_id=principal.tenant_id, env_id=env_id, user_id=principal.user_id, ttl_s=ttl,
        )
        result: dict[str, Any] = {
            "access_token": token, "token_type": "Bearer", "expires_in": ttl,
            "principal": _principal_payload(principal, env_id),
        }
        if refresh_token is not None:
            result["_refresh_token"] = refresh_token
            result["refresh_expires_at"] = refresh_expires_at.isoformat() if refresh_expires_at else None
        return result

    # ------------------------------------------------------------- operations
    def login(
        self, username: str, password: str, *, env_id: str | None = None,
        client_ip: str = "unknown", now: datetime | None = None,
    ) -> dict[str, Any]:
        username = (username or "").strip().lower()
        if not username or not password:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "username and password are required")
        now = now or now_db()
        key = self._attempt_key(username, client_ip)
        max_failures = _env_int("ASA_AUTH_MAX_FAILURES", DEFAULT_MAX_FAILURES)
        lock_seconds = _env_int("ASA_AUTH_LOCK_SECONDS", DEFAULT_LOCK_SECONDS)
        window_s = _env_int("ASA_AUTH_ATTEMPT_WINDOW_S", DEFAULT_ATTEMPT_WINDOW_S)
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT failures, window_started_at, locked_until FROM auth_login_attempts "
                    "WHERE attempt_key=%s FOR UPDATE",
                    (key,),
                )
                attempts = cur.fetchone()
                if attempts and attempts.get("locked_until") and attempts["locked_until"] > now:
                    conn.commit()
                    raise AppError(ErrorCode.BUDGET_EXHAUSTED, "too many failed login attempts; try later")
                cur.execute(
                    "SELECT c.credential_id, c.tenant_id, c.user_id, c.password_hash, c.status, u.status AS user_status "
                    "FROM auth_credentials c JOIN users u ON u.user_id=c.user_id "
                    "WHERE c.username=%s",
                    (username,),
                )
                cred = cur.fetchone()
                valid = bool(
                    cred and cred["status"] == "ACTIVE" and cred["user_status"] == "ACTIVE"
                    and verify_password(password, cred["password_hash"])
                )
                if not valid:
                    failures = 1
                    window_started = now
                    if attempts:
                        elapsed = (now - attempts["window_started_at"]).total_seconds()
                        if elapsed <= window_s:
                            failures = int(attempts["failures"]) + 1
                            window_started = attempts["window_started_at"]
                    locked_until = now + timedelta(seconds=lock_seconds) if failures >= max_failures else None
                    cur.execute(
                        "INSERT INTO auth_login_attempts (attempt_key, failures, window_started_at, "
                        " locked_until, updated_at) VALUES (%s,%s,%s,%s,%s) "
                        "ON DUPLICATE KEY UPDATE failures=VALUES(failures), "
                        " window_started_at=VALUES(window_started_at), locked_until=VALUES(locked_until), "
                        " updated_at=VALUES(updated_at)",
                        (key, failures, window_started, locked_until, now),
                    )
                    conn.commit()
                    raise AppError(ErrorCode.UNAUTHORIZED, "invalid username or password")
                resolved_env = self._resolve_environment(cur, cred["tenant_id"], env_id)
                cur.execute("DELETE FROM auth_login_attempts WHERE attempt_key=%s", (key,))
                _, refresh_raw, refresh_exp = self._issue_refresh(
                    cur, tenant_id=cred["tenant_id"], user_id=cred["user_id"], env_id=resolved_env,
                    family_id=None, now=now,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        principal = self.identity.load_principal(cred["tenant_id"], cred["user_id"])
        if principal is None:
            raise AppError(ErrorCode.UNAUTHORIZED, "unknown or inactive principal")
        return self._access_response(
            principal, resolved_env, refresh_token=refresh_raw, refresh_expires_at=refresh_exp,
        )

    def refresh(self, refresh_token: str | None, *, now: datetime | None = None) -> dict[str, Any]:
        if not refresh_token:
            raise AppError(ErrorCode.UNAUTHORIZED, "missing refresh token")
        now = now or now_db()
        token_hash = sha256_hex(refresh_token)
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM auth_refresh_tokens WHERE token_hash=%s FOR UPDATE",
                    (token_hash,),
                )
                row = cur.fetchone()
                if row is None:
                    conn.commit()
                    raise AppError(ErrorCode.UNAUTHORIZED, "invalid refresh token")
                if row["status"] != "ACTIVE":
                    if row["status"] in {"ROTATED", "REVOKED"}:
                        # Replay of a consumed token revokes every still-active token in the family.
                        cur.execute(
                            "UPDATE auth_refresh_tokens SET status='REVOKED', revoked_reason='REUSE_DETECTED', "
                            " rotated_at=COALESCE(rotated_at, %s) WHERE family_id=%s AND status='ACTIVE'",
                            (now, row["family_id"]),
                        )
                    conn.commit()
                    raise AppError(ErrorCode.UNAUTHORIZED, "refresh token is no longer active")
                if row["expires_at"] <= now:
                    cur.execute(
                        "UPDATE auth_refresh_tokens SET status='EXPIRED', revoked_reason='EXPIRED' WHERE token_id=%s",
                        (row["token_id"],),
                    )
                    conn.commit()
                    raise AppError(ErrorCode.UNAUTHORIZED, "refresh token expired")
                principal = self.identity.load_principal(row["tenant_id"], row["user_id"])
                if principal is None:
                    conn.commit()
                    raise AppError(ErrorCode.UNAUTHORIZED, "unknown or inactive principal")
                cur.execute("SELECT tenant_id FROM environments WHERE env_id=%s", (row["env_id"],))
                env = cur.fetchone()
                if env is None or env["tenant_id"] != row["tenant_id"]:
                    conn.commit()
                    raise AppError(ErrorCode.UNAUTHORIZED, "invalid refresh token scope")
                new_id, new_raw, new_exp = self._issue_refresh(
                    cur, tenant_id=row["tenant_id"], user_id=row["user_id"], env_id=row["env_id"],
                    family_id=row["family_id"], now=now,
                )
                cur.execute(
                    "UPDATE auth_refresh_tokens SET status='ROTATED', rotated_at=%s, replaced_by=%s "
                    "WHERE token_id=%s AND status='ACTIVE'",
                    (now, new_id, row["token_id"]),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.UNAUTHORIZED, "refresh token rotation conflict")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self._access_response(
            principal, row["env_id"], refresh_token=new_raw, refresh_expires_at=new_exp,
        )

    def logout(self, refresh_token: str | None, *, now: datetime | None = None) -> bool:
        if not refresh_token:
            return False
        now = now or now_db()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT family_id FROM auth_refresh_tokens WHERE token_hash=%s",
                    (sha256_hex(refresh_token),),
                )
                row = cur.fetchone()
                if row is None:
                    conn.commit()
                    return False
                cur.execute(
                    "UPDATE auth_refresh_tokens SET status='REVOKED', revoked_reason='LOGOUT', rotated_at=%s "
                    "WHERE family_id=%s AND status='ACTIVE'",
                    (now, row["family_id"]),
                )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def authenticate_access_token(self, token: str) -> tuple[Principal, str]:
        claims = decode_access_token(token)
        tenant_id = str(claims["tenant_id"])
        env_id = str(claims["env_id"])
        user_id = str(claims["sub"])
        principal = self.identity.load_principal(tenant_id, user_id)
        if principal is None:
            raise AppError(ErrorCode.UNAUTHORIZED, "unknown or inactive principal")
        conn = self._conn(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT tenant_id FROM environments WHERE env_id=%s", (env_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None or row["tenant_id"] != tenant_id:
            raise AppError(ErrorCode.FORBIDDEN, "environment does not belong to tenant")
        return principal, env_id


def me_payload(principal: Principal, env_id: str) -> dict[str, Any]:
    return {"principal": _principal_payload(principal, env_id)}


__all__ = [
    "AUTH_MODES", "DEMO_CREDENTIAL_USERS", "DEMO_PASSWORD", "REFRESH_COOKIE", "REFRESH_COOKIE_PATH",
    "AuthService", "auth_config", "auth_mode", "decode_access_token", "hash_password",
    "is_production", "issue_access_token", "me_payload", "validate_auth_settings", "verify_password",
]

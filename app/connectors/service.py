# -*- coding: utf-8 -*-
"""Connector metadata and single-authority registry backed by asa_intel."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pymysql
from pymysql.err import IntegrityError

from app.connectors.capabilities import CONNECTOR_CAPABILITIES, capabilities_for
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import canonical_json, make_id, now_db


class ConnectorService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def _connect(self):
        return intel_connect(self.database, autocommit=False)

    def register(
        self,
        connector_id: str,
        tenant_id: str,
        env_id: str,
        kind: str,
        name: str,
        base_url: str,
        secret_ref: str = "env:ASA_SANDBOX_TOKEN",
        status: str = "ACTIVE",
        capabilities: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        if not connector_id or len(connector_id) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "connector_id must be 1..24 chars")
        kind = str(kind).upper()
        if kind not in CONNECTOR_CAPABILITIES:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"unknown connector kind: {kind}")
        if status not in ("ACTIVE", "DISABLED", "ERROR"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid connector status: {status}")
        caps = capabilities if capabilities is not None else capabilities_for(kind)
        if caps.get("write_actions") and not caps.get("receipt_query"):
            raise AppError(
                ErrorCode.CONNECTOR_UNSUPPORTED,
                "write_actions require receipt_query capability",
            )
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO connectors
                      (connector_id, tenant_id, env_id, kind, name, base_url, secret_ref,
                       status, capabilities_json, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        connector_id, tenant_id, env_id, kind, name, base_url, secret_ref,
                        status, canonical_json(caps), created_at or now_db(),
                    ),
                )
            conn.commit()
        except IntegrityError as exc:
            conn.rollback()
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"connector register failed (duplicate or bad env): {exc}") from exc
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {
            "connector_id": connector_id, "tenant_id": tenant_id, "env_id": env_id,
            "kind": kind, "status": status, "capabilities": caps,
        }

    def get(self, connector_id: str, database: str | None = None) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM connectors WHERE connector_id=%s", (connector_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        result = dict(row)
        if isinstance(result.get("capabilities_json"), str):
            result["capabilities_json"] = json.loads(result["capabilities_json"])
        return result

    def set_authority(
        self,
        tenant_id: str,
        env_id: str,
        data_domain: str,
        connector_id: str,
        *,
        authority_id: str | None = None,
        active: bool = True,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM connectors WHERE connector_id=%s", (connector_id,))
                connector = cur.fetchone()
                if connector is None:
                    raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
                if connector["tenant_id"] != tenant_id or connector["env_id"] != env_id:
                    raise AppError(ErrorCode.FORBIDDEN, "connector does not belong to tenant/env")
                if connector["status"] != "ACTIVE" and active:
                    raise AppError(ErrorCode.CONNECTOR_DISABLED, "disabled connector cannot be authority")
                caps = json.loads(connector["capabilities_json"]) if isinstance(connector["capabilities_json"], str) else connector["capabilities_json"]
                if not caps.get("implemented") or data_domain not in caps.get("read_domains", []):
                    raise AppError(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{connector['kind']} cannot be authority for domain {data_domain}",
                    )
                auth_id = authority_id or make_id("AUT-", tenant_id, env_id, data_domain, connector_id)
                cur.execute(
                    """
                    INSERT INTO connector_authority
                      (authority_id, tenant_id, env_id, data_domain, connector_id, active, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (auth_id, tenant_id, env_id, data_domain, connector_id, 1 if active else 0, created_at or now_db()),
                )
            conn.commit()
        except AppError:
            conn.rollback()
            raise
        except IntegrityError as exc:
            conn.rollback()
            raise AppError(ErrorCode.AUTHORITY_CONFLICT, f"authority already active for {tenant_id}/{env_id}/{data_domain}") from exc
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {
            "authority_id": auth_id, "tenant_id": tenant_id, "env_id": env_id,
            "data_domain": data_domain, "connector_id": connector_id, "active": bool(active),
        }

    def get_authority(self, tenant_id: str, env_id: str, data_domain: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT * FROM connector_authority
                    WHERE tenant_id=%s AND env_id=%s AND data_domain=%s AND active=1
                    """,
                    (tenant_id, env_id, data_domain),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def deactivate_authority(self, authority_id: str, tenant_id: str, env_id: str) -> None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE connector_authority SET active=0 WHERE authority_id=%s AND tenant_id=%s AND env_id=%s",
                    (authority_id, tenant_id, env_id),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.NOT_FOUND, f"authority not found: {authority_id}")
            conn.commit()
        except AppError:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def test_connection(self, connector_id: str, adapter: Any) -> dict[str, Any]:
        """Delegate a connection probe without exposing secret_ref."""
        connector = self.get(connector_id)
        if connector is None:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
        if str(connector["kind"]).upper() != str(getattr(adapter, "kind", "")).upper():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "adapter kind does not match registered connector")
        if connector["status"] != "ACTIVE":
            raise AppError(ErrorCode.CONNECTOR_DISABLED, f"connector not active: {connector_id}")
        probe = adapter.test_connection(connector["tenant_id"], connector["env_id"])
        return {
            "connector_id": connector_id,
            "tenant_id": connector["tenant_id"],
            "env_id": connector["env_id"],
            "kind": connector["kind"],
            "status": connector["status"],
            "ok": bool(probe.get("ok")),
            "kind_echo": probe.get("kind"),
        }

    def test_configured_connection(self, connector_id: str, *, client: Any | None = None) -> dict[str, Any]:
        """Resolve adapter from connector capabilities (sandbox or vendor_rest) and probe."""
        from app.connectors.factory import adapter_for_connector

        connector = self.get(connector_id)
        if connector is None:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
        adapter = adapter_for_connector(connector, client=client)
        return self.test_connection(connector_id, adapter)

    def assert_capability(self, connector_id: str, capability: str, value: Any = None) -> dict[str, Any]:
        """Fail closed when a connector does not declare the requested capability."""
        connector = self.get(connector_id)
        if connector is None:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
        if connector["status"] != "ACTIVE":
            raise AppError(ErrorCode.CONNECTOR_DISABLED, f"connector not active: {connector_id}")
        caps = connector.get("capabilities_json") or {}
        allowed = False
        if capability == "read_domains":
            allowed = bool(caps.get("implemented")) and value in caps.get("read_domains", [])
        elif capability == "write_actions":
            allowed = value in caps.get("write_actions", []) and bool(caps.get("receipt_query"))
        elif capability in ("receipt_query", "webhook", "import"):
            allowed = bool(caps.get(capability))
        else:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unknown capability: {capability}")
        if not allowed:
            raise AppError(
                ErrorCode.CONNECTOR_UNSUPPORTED,
                f"{connector['kind']} connector lacks capability {capability}={value!r}",
            )
        return caps

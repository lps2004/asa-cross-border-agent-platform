# -*- coding: utf-8 -*-
"""Tool Registry backed by asa_intel.tool_registry (service-side source of truth)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, sha256_hex
from app.tools.definitions import CORE_TOOL_SPECS
from app.tools.models import ToolSpec


def _loads(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        return json.loads(value)
    return value


class ToolRegistry:
    def __init__(self, database: str | None = None):
        self.database = database

    def _connect(self, *, autocommit: bool = True):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    def sync_defaults(self) -> int:
        return self.sync_specs(CORE_TOOL_SPECS)

    def sync_specs(self, specs: tuple[ToolSpec, ...] | list[ToolSpec]) -> int:
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                for spec in specs:
                    cur.execute(
                        "INSERT INTO tool_registry "
                        "(tool_name, version, kind, allowed_roles_json, schema_json, timeout_ms, status, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                        "ON DUPLICATE KEY UPDATE kind=VALUES(kind), allowed_roles_json=VALUES(allowed_roles_json), "
                        "schema_json=VALUES(schema_json), timeout_ms=VALUES(timeout_ms), status=VALUES(status)",
                        (
                            spec.tool_name, spec.version, spec.kind,
                            json.dumps(list(spec.allowed_roles), ensure_ascii=False),
                            json.dumps(spec.schema, ensure_ascii=False, sort_keys=True),
                            int(spec.timeout_ms), spec.status, now,
                        ),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return len(specs)

    @staticmethod
    def _row_to_spec(row: dict[str, Any]) -> ToolSpec:
        return ToolSpec(
            tool_name=row["tool_name"],
            version=row["version"],
            kind=row["kind"],
            allowed_roles=tuple(str(r) for r in _loads(row["allowed_roles_json"])),
            schema=_loads(row["schema_json"]),
            timeout_ms=int(row["timeout_ms"]),
            status=row["status"],
        )

    def resolve(self, tool_name: str, version: str | None = None) -> ToolSpec | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                if version:
                    cur.execute(
                        "SELECT tool_name, version, kind, allowed_roles_json, schema_json, timeout_ms, status "
                        "FROM tool_registry WHERE tool_name=%s AND version=%s",
                        (tool_name, version),
                    )
                else:
                    cur.execute(
                        "SELECT tool_name, version, kind, allowed_roles_json, schema_json, timeout_ms, status "
                        "FROM tool_registry WHERE tool_name=%s ORDER BY version DESC LIMIT 1",
                        (tool_name,),
                    )
                row = cur.fetchone()
                return self._row_to_spec(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def spec_lock_digest(spec: ToolSpec) -> str:
        payload = {
            "tool_name": spec.tool_name,
            "version": spec.version,
            "kind": spec.kind,
            "allowed_roles": list(spec.allowed_roles),
            "schema": spec.schema,
            "timeout_ms": int(spec.timeout_ms),
            "status": spec.status,
        }
        return sha256_hex(canonical_json(payload))

    def assert_locked(
        self, names: tuple[str, ...] | list[str] | None = None,
        specs: tuple[ToolSpec, ...] | list[ToolSpec] | None = None,
    ) -> dict[str, str]:
        """Verify registered tools match the canonical locked version/schema digest."""
        canonical = {s.tool_name: s for s in (specs if specs is not None else CORE_TOOL_SPECS)}
        selected = list(names) if names is not None else list(canonical)
        locked: dict[str, str] = {}
        for name in selected:
            expected = canonical.get(name)
            if expected is None:
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"unknown canonical tool: {name}")
            actual = self.resolve(name)
            if (
                actual is None
                or actual.version != expected.version
                or actual.status != "ACTIVE"
                or self.spec_lock_digest(actual) != self.spec_lock_digest(expected)
            ):
                raise AppError(
                    ErrorCode.ARTIFACT_INVALID,
                    f"tool schema/version drift detected: {name}",
                )
            locked[name] = actual.version
        return locked

    def list_all(self) -> list[ToolSpec]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tool_name, version, kind, allowed_roles_json, schema_json, timeout_ms, status "
                    "FROM tool_registry ORDER BY tool_name, version"
                )
                return [self._row_to_spec(r) for r in cur.fetchall()]
        finally:
            conn.close()
# -*- coding: utf-8 -*-
"""Read-only Neo4j client with application guard, read transaction, timeout and result scope re-check."""
from __future__ import annotations

import json
import time
from typing import Any

from neo4j import GraphDatabase, READ_ACCESS
from neo4j.exceptions import ClientError, DriverError, Neo4jError, ServiceUnavailable, SessionExpired
from neo4j.graph import Node, Path, Relationship

from app.domain.errors import AppError, ErrorCode
from app.graph.config import Neo4jConfig, redact_text
from app.graph.guard import assert_read_only_cypher

MAX_ROWS = 50
MAX_RESULT_BYTES = 20 * 1024


def _serialize(value: Any) -> Any:
    if isinstance(value, Node):
        return {
            "kind": "node",
            "labels": sorted(value.labels),
            "properties": dict(value),
        }
    if isinstance(value, Relationship):
        return {
            "kind": "relationship",
            "type": value.type,
            "start": value.start_node["key"] if value.start_node is not None else None,
            "end": value.end_node["key"] if value.end_node is not None else None,
            "properties": dict(value),
        }
    if isinstance(value, Path):
        nodes = [_serialize(n) for n in value.nodes]
        rels = [_serialize(r) for r in value.relationships]
        return {"kind": "path", "nodes": nodes, "relationships": rels, "length": len(rels)}
    if isinstance(value, dict):
        return {str(k): _serialize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def verify_scope(
    value: Any, *, tenant_id: str, env_id: str, snapshot_id: str,
    allowed_warehouses: set[str] | None = None,
) -> None:
    """Re-check every returned node/edge's scope properties after the database round-trip."""
    if isinstance(value, dict):
        props = value.get("properties")
        if isinstance(props, dict) and any(k in props for k in ("tenant_id", "env_id", "snapshot_id")):
            if props.get("tenant_id") != tenant_id:
                raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "result node/edge belongs to another tenant")
            if props.get("env_id") != env_id:
                raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "result node/edge belongs to another environment")
            if props.get("snapshot_id") != snapshot_id:
                raise AppError(ErrorCode.SNAPSHOT_MISMATCH, "result node/edge belongs to another snapshot")
            if allowed_warehouses is not None:
                labels = set(value.get("labels") or [])
                if "Warehouse" in labels and props.get("warehouse_id") not in allowed_warehouses:
                    raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "warehouse out of caller scope")
                if "SKU" in labels and props.get("warehouse_id") not in allowed_warehouses:
                    raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "SKU warehouse out of caller scope")
        for child in value.values():
            verify_scope(child, tenant_id=tenant_id, env_id=env_id, snapshot_id=snapshot_id,
                         allowed_warehouses=allowed_warehouses)
        return
    if isinstance(value, list):
        for child in value:
            verify_scope(child, tenant_id=tenant_id, env_id=env_id, snapshot_id=snapshot_id,
                         allowed_warehouses=allowed_warehouses)


class Neo4jGraphReader:
    """Only exposes guarded read queries via the reader credential and READ_ACCESS transaction."""

    def __init__(self, config: Neo4jConfig | None = None, *, driver=None,
                 timeout_s: float = 2.0, max_rows: int = MAX_ROWS,
                 max_bytes: int = MAX_RESULT_BYTES) -> None:
        self.config = config or Neo4jConfig.from_env()
        self.timeout_s = float(timeout_s) if timeout_s is not None else 2.0
        self.max_rows = max_rows
        self.max_bytes = max_bytes
        self._own_driver = driver is None
        if driver is not None:
            self._driver = driver
        else:
            self.config.validate_reader()
            self._driver = GraphDatabase.driver(
                self.config.uri, auth=(self.config.user, self.config.password), connection_timeout=5,
            )

    def close(self) -> None:
        if self._own_driver:
            self._driver.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _safe_message(self, exc: Exception) -> str:
        secrets = [self.config.password, self.config.write_password, self.config.admin_password]
        return redact_text(str(exc), secrets)[:240]

    def read(self, cypher: str, params: dict[str, Any] | None = None, *,
             timeout_s: float | None = None) -> dict[str, Any]:
        assert_read_only_cypher(cypher)
        params = params or {}
        timeout = self.timeout_s if timeout_s is None else float(timeout_s)
        started = time.monotonic()

        def work(tx):
            result = tx.run(cypher, params, timeout=timeout)
            rows = []
            for record in result:
                rows.append({key: record[key] for key in record.keys()})
            return rows

        try:
            with self._driver.session(database=self.config.database, default_access_mode=READ_ACCESS) as session:
                rows = session.execute_read(work)
        except (Neo4jError, DriverError, ServiceUnavailable, SessionExpired, ClientError) as exc:
            msg = self._safe_message(exc)
            lowered = msg.lower()
            if "timeout" in lowered or "timed out" in lowered or "transaction" in lowered and "time" in lowered:
                raise AppError(ErrorCode.TOOL_TIMEOUT, f"graph query timed out after {timeout:.1f}s") from None
            raise AppError(ErrorCode.CYPHER_INVALID, f"graph read failed: {msg}") from None
        except Exception as exc:  # noqa: BLE001
            # Injected/fake driver timeouts and unexpected failures are normalized without leaking secrets.
            msg = self._safe_message(exc)
            if "timeout" in msg.lower() or "timed out" in msg.lower():
                raise AppError(ErrorCode.TOOL_TIMEOUT, f"graph query timed out after {timeout:.1f}s") from None
            raise AppError(ErrorCode.CYPHER_INVALID, f"graph read failed: {msg}") from None

        elapsed = time.monotonic() - started
        if elapsed > timeout:
            raise AppError(ErrorCode.TOOL_TIMEOUT, f"graph query timed out after {timeout:.1f}s")
        serialized = [_serialize(row) for row in list(rows or [])]
        total_seen = len(serialized)
        truncated = total_seen > self.max_rows
        if truncated:
            serialized = serialized[: self.max_rows]
        # Bound serialized payload size; deterministic prefix truncation with explicit flag.
        kept: list[Any] = []
        used = 2
        for row in serialized:
            encoded = json.dumps(row, ensure_ascii=False, default=str)
            if used + len(encoded.encode("utf-8")) > self.max_bytes and kept:
                truncated = True
                break
            if used + len(encoded.encode("utf-8")) > self.max_bytes and not kept:
                truncated = True
                break
            kept.append(row)
            used += len(encoded.encode("utf-8"))
        return {
            "rows": kept,
            "row_count": len(kept),
            "total_rows_seen": total_seen,
            "truncated": truncated,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
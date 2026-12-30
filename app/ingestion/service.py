# -*- coding: utf-8 -*-
"""Incremental ingestion: current authority gate, versioned raw records, cursor commit."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.connectors.ports import ConnectorPort, PullPage
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import canonical_json, make_id, now_db, parse_iso_to_db, sha256_hex


@dataclass(frozen=True)
class PullSummary:
    connector_id: str
    data_domain: str
    records_received: int
    raw_inserted: int
    raw_unchanged: int
    previous_cursor: str | None
    next_cursor: str | None
    has_more: bool
    cursor_committed: bool


class IngestionService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    @staticmethod
    def _validate_record(record) -> None:
        if not str(getattr(record, "entity_type", "") or "").strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "record missing entity_type")
        if not str(getattr(record, "external_id", "") or "").strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "record missing external_id")
        if not isinstance(getattr(record, "payload", None), dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "record payload must be an object")

    def pull(
        self,
        connector_id: str,
        adapter: ConnectorPort,
        data_domain: str,
        *,
        limit: int = 100,
        observed_at: datetime | None = None,
    ) -> PullSummary:
        if not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "limit must be 1..1000")

        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM connectors WHERE connector_id=%s", (connector_id,))
                connector = cur.fetchone()
                if connector is None:
                    raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
                if str(connector["kind"]).upper() != str(adapter.kind).upper():
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "adapter kind does not match registered connector")
                if connector["status"] != "ACTIVE":
                    raise AppError(ErrorCode.CONNECTOR_DISABLED, f"connector not active: {connector_id}")

                caps = json.loads(connector["capabilities_json"]) if isinstance(connector["capabilities_json"], str) else connector["capabilities_json"]
                if not caps.get("implemented") or data_domain not in caps.get("read_domains", []):
                    raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{connector['kind']} does not implement domain {data_domain}")

                tenant_id = connector["tenant_id"]
                env_id = connector["env_id"]
                cur.execute(
                    """
                    SELECT authority_id FROM connector_authority
                    WHERE tenant_id=%s AND env_id=%s AND data_domain=%s
                      AND connector_id=%s AND active=1
                    """,
                    (tenant_id, env_id, data_domain, connector_id),
                )
                if cur.fetchone() is None:
                    raise AppError(
                        ErrorCode.AUTHORITY_REQUIRED,
                        f"connector {connector_id} is not the active authority for {tenant_id}/{env_id}/{data_domain}",
                    )

                cur.execute(
                    "SELECT cursor_value FROM sync_cursors WHERE connector_id=%s AND data_domain=%s",
                    (connector_id, data_domain),
                )
                cursor_row = cur.fetchone()
                previous_cursor = cursor_row["cursor_value"] if cursor_row else None

                page: PullPage = adapter.pull_incremental(
                    tenant_id, env_id, data_domain, cursor=previous_cursor, limit=limit
                )
                if page.domain != data_domain:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "adapter returned a different data domain")
                if page.has_more and page.next_cursor is None:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "adapter reported has_more without next_cursor")
                if len(page.records) > limit:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "adapter returned more records than limit")

                insert_cursor = observed_at or now_db()
                inserted = 0
                unchanged = 0
                for record in page.records:
                    self._validate_record(record)
                    payload = record.payload
                    payload_hash = sha256_hex(canonical_json(payload))
                    cur.execute(
                        """
                        SELECT raw_id, version, payload_hash FROM raw_records
                        WHERE connector_id=%s AND entity_type=%s AND external_id=%s
                        ORDER BY version DESC LIMIT 1
                        """,
                        (connector_id, record.entity_type, record.external_id),
                    )
                    latest = cur.fetchone()
                    if latest is not None and latest["payload_hash"] == payload_hash:
                        unchanged += 1
                        continue
                    version = int(latest["version"]) + 1 if latest is not None else 1
                    raw_id = make_id("RAW-", connector_id, record.entity_type, record.external_id, version)
                    cur.execute(
                        """
                        INSERT INTO raw_records
                          (raw_id, tenant_id, env_id, connector_id, entity_type, external_id,
                           source_updated_at, observed_at, as_of, payload_json, payload_hash, version)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            raw_id, tenant_id, env_id, connector_id, record.entity_type, record.external_id,
                            parse_iso_to_db(record.source_updated_at), insert_cursor, parse_iso_to_db(record.as_of),
                            canonical_json(payload), payload_hash, version,
                        ),
                    )
                    inserted += 1

                next_cursor = page.next_cursor if page.next_cursor is not None else previous_cursor
                cur.execute(
                    """
                    INSERT INTO sync_cursors (connector_id, data_domain, cursor_value, status, updated_at)
                    VALUES (%s, %s, %s, 'OK', %s)
                    ON DUPLICATE KEY UPDATE
                      cursor_value=VALUES(cursor_value), status='OK', updated_at=VALUES(updated_at)
                    """,
                    (connector_id, data_domain, next_cursor, insert_cursor),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return PullSummary(
            connector_id=connector_id,
            data_domain=data_domain,
            records_received=len(page.records),
            raw_inserted=inserted,
            raw_unchanged=unchanged,
            previous_cursor=previous_cursor,
            next_cursor=next_cursor,
            has_more=bool(page.has_more),
            cursor_committed=True,
        )

    def pull_configured(
        self,
        connector_id: str,
        data_domain: str,
        *,
        limit: int = 100,
        observed_at: datetime | None = None,
        client: Any | None = None,
    ) -> PullSummary:
        """Resolve the registered connector's adapter (sandbox or vendor_rest) and pull."""
        from app.connectors.factory import adapter_for_connector
        from app.connectors.service import ConnectorService

        connector = ConnectorService(self.database).get(connector_id)
        if connector is None:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
        adapter = adapter_for_connector(connector, client=client)
        return self.pull(connector_id, adapter, data_domain, limit=limit, observed_at=observed_at)

    def get_cursor(self, connector_id: str, data_domain: str) -> str | None:
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT cursor_value FROM sync_cursors WHERE connector_id=%s AND data_domain=%s",
                    (connector_id, data_domain),
                )
                row = cur.fetchone()
                return row["cursor_value"] if row else None
        finally:
            conn.close()
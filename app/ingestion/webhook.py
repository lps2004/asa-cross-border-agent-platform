# -*- coding: utf-8 -*-
"""M5 webhook intake: capability/authority gate, HMAC verification, dedup, conflict isolation."""
from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from app.connectors.capabilities import DATA_DOMAIN_ENTITY
from app.connectors.ports import ConnectorRecord
from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import canonical_json, make_id, now_db, parse_iso_to_db, sha256_hex
from app.ingestion.service import IngestionService

WEBHOOK_DOMAIN_BY_KIND: dict[str, str] = {"OMS": "orders", "CHANNEL": "shops"}
MAX_WEBHOOK_BYTES = 1_048_576
TIMESTAMP_WINDOW_SECONDS = 300


class WebhookService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def _connect(self):
        return intel_connect(self.database, autocommit=False)

    @staticmethod
    def _headers_lower(headers: dict[str, Any] | None) -> dict[str, str]:
        return {str(k).lower(): str(v) for k, v in (headers or {}).items()}

    @staticmethod
    def _parse_event(body: bytes, data_domain: str) -> ConnectorRecord:
        try:
            data = json.loads(body.decode("utf-8"))
        except Exception as exc:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"webhook body must be JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "webhook body must be a JSON object")
        payload = data.get("payload")
        if not isinstance(payload, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "webhook payload must be an object")
        entity_type = str(data.get("entity_type") or "").strip()
        expected = DATA_DOMAIN_ENTITY.get(data_domain)
        if expected and entity_type != expected:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"entity_type must be {expected} for domain {data_domain}")
        record = ConnectorRecord(
            entity_type=entity_type,
            external_id=str(data.get("external_id") or "").strip(),
            payload=payload,
            source_updated_at=data.get("source_updated_at"),
            as_of=data.get("as_of"),
            cursor=None,
        )
        IngestionService._validate_record(record)
        for key in ("source_updated_at", "as_of"):
            if getattr(record, key):
                try:
                    parse_iso_to_db(getattr(record, key))
                except Exception as exc:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid {key}: {exc}") from exc
        return record

    @staticmethod
    def _insert_raw(cur, connector: dict[str, Any], record: ConnectorRecord, observed_at: datetime):
        payload_hash = sha256_hex(canonical_json(record.payload))
        tenant_id = connector["tenant_id"]
        env_id = connector["env_id"]
        connector_id = connector["connector_id"]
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
            return None, False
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
                parse_iso_to_db(record.source_updated_at), observed_at, parse_iso_to_db(record.as_of),
                canonical_json(record.payload), payload_hash, version,
            ),
        )
        return raw_id, True

    def receive(
        self,
        connector_id: str,
        adapter: Any,
        headers: dict[str, Any] | None,
        body: bytes | str,
        *,
        now: datetime | None = None,
        trace_id: str | None = None,
        role_code: str | None = None,
    ) -> dict[str, Any]:
        raw_body = body if isinstance(body, bytes) else str(body).encode("utf-8")
        if len(raw_body) > MAX_WEBHOOK_BYTES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "webhook payload exceeds 1MiB")
        h = self._headers_lower(headers)
        ts_raw, sig_raw, event_id_hdr = (
            h.get("x-asa-timestamp"), h.get("x-asa-signature"), h.get("x-asa-event-id"),
        )
        if not ts_raw or not sig_raw or not event_id_hdr:
            raise AppError(ErrorCode.WEBHOOK_SIGNATURE_INVALID, "missing X-ASA-Timestamp/Signature/Event-Id")
        try:
            ts = int(ts_raw)
        except (TypeError, ValueError) as exc:
            raise AppError(ErrorCode.WEBHOOK_TIMESTAMP_INVALID, "timestamp must be unix seconds") from exc
        now_ts = int((now or now_db()).timestamp()) if now is not None else int(time.time())
        if abs(now_ts - ts) > TIMESTAMP_WINDOW_SECONDS:
            raise AppError(ErrorCode.WEBHOOK_TIMESTAMP_INVALID, "timestamp outside +/-300s window")

        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM connectors WHERE connector_id=%s", (connector_id,))
                row = cur.fetchone()
            if row is None:
                raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
            connector = dict(row)
            if connector["status"] != "ACTIVE":
                raise AppError(ErrorCode.CONNECTOR_DISABLED, f"connector not active: {connector_id}")
            if str(connector["kind"]).upper() != str(getattr(adapter, "kind", "")).upper():
                raise AppError(ErrorCode.INVALID_ARGUMENT, "adapter kind does not match registered connector")
            caps = connector["capabilities_json"]
            if isinstance(caps, str):
                caps = json.loads(caps)
            data_domain = WEBHOOK_DOMAIN_BY_KIND.get(str(connector["kind"]).upper())
            if not caps.get("webhook") or data_domain is None:
                raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{connector['kind']} webhook is not declared")
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT authority_id FROM connector_authority
                    WHERE tenant_id=%s AND env_id=%s AND data_domain=%s AND connector_id=%s AND active=1
                    """,
                    (connector["tenant_id"], connector["env_id"], data_domain, connector_id),
                )
                if cur.fetchone() is None:
                    raise AppError(ErrorCode.AUTHORITY_REQUIRED, "connector is not the active authority for webhook domain")
            tenant_id, env_id = connector["tenant_id"], connector["env_id"]
            record = self._parse_event(raw_body, data_domain)
            verified = adapter.webhook_verify(tenant_id, env_id, h, raw_body)
            if not verified.get("ok"):
                raise AppError(ErrorCode.WEBHOOK_SIGNATURE_INVALID, "webhook verification failed")
            if str(verified.get("event_id") or "") != str(event_id_hdr):
                raise AppError(ErrorCode.WEBHOOK_SIGNATURE_INVALID, "verified event id mismatch")

            payload_hash = sha256_hex(raw_body)
            external_event_id = str(event_id_hdr)[:96]
            observed = now or now_db()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT event_id, payload_hash, status FROM webhook_events
                    WHERE connector_id=%s AND external_event_id=%s ORDER BY received_at, event_id
                    """,
                    (connector_id, external_event_id),
                )
                existing = cur.fetchall()
                same = next((e for e in existing if e["payload_hash"] == payload_hash), None)
                if same is not None:
                    append_intel_audit(
                        conn, actor=f"webhook:{connector_id}", role_code=role_code,
                        action="webhook_duplicate", target=connector_id,
                        detail={"tenant_id": tenant_id, "env_id": env_id, "external_event_id": external_event_id,
                                "event_id": same["event_id"]}, trace_id=trace_id,
                    )
                    conn.commit()
                    return {
                        "status": "DUPLICATE", "duplicate": True, "event_id": same["event_id"],
                        "connector_id": connector_id, "external_event_id": external_event_id,
                        "payload_hash": payload_hash, "raw_id": None, "raw_inserted": False,
                    }
                event_row_id = make_id("WHE-", connector_id, external_event_id, payload_hash)
                if existing:
                    cur.execute(
                        """
                        INSERT INTO webhook_events
                          (event_id, tenant_id, connector_id, external_event_id, payload_hash, status, received_at)
                        VALUES (%s, %s, %s, %s, %s, 'CONFLICT', %s)
                        """,
                        (event_row_id, tenant_id, connector_id, external_event_id, payload_hash, observed),
                    )
                    issue_id = make_id("QI-", tenant_id, env_id, data_domain, record.entity_type,
                                       record.external_id, "CONFLICT", event_row_id)
                    cur.execute(
                        """
                        INSERT INTO quality_issues
                          (issue_id, tenant_id, env_id, data_domain, entity_type, entity_id,
                           issue_type, severity, status, detected_at, detail_json)
                        VALUES (%s, %s, %s, %s, %s, %s, 'CONFLICT', 'HIGH', 'ISOLATED', %s, %s)
                        """,
                        (
                            issue_id, tenant_id, env_id, data_domain, record.entity_type,
                            record.external_id, observed,
                            canonical_json({
                                "source": "WEBHOOK", "event_id": event_row_id,
                                "external_event_id": external_event_id, "payload_hash": payload_hash,
                                "existing_event_id": existing[0]["event_id"],
                                "existing_payload_hash": existing[0]["payload_hash"],
                            }),
                        ),
                    )
                    append_intel_audit(
                        conn, actor=f"webhook:{connector_id}", role_code=role_code,
                        action="webhook_conflict", target=connector_id,
                        detail={"tenant_id": tenant_id, "env_id": env_id, "event_id": event_row_id,
                                "issue_id": issue_id}, trace_id=trace_id,
                    )
                    conn.commit()
                    return {
                        "status": "CONFLICT", "duplicate": False, "event_id": event_row_id,
                        "connector_id": connector_id, "external_event_id": external_event_id,
                        "payload_hash": payload_hash, "raw_id": None, "raw_inserted": False,
                        "quality_issue_id": issue_id, "quality_status": "ISOLATED",
                    }
                cur.execute(
                    """
                    INSERT INTO webhook_events
                      (event_id, tenant_id, connector_id, external_event_id, payload_hash, status, received_at)
                    VALUES (%s, %s, %s, %s, %s, 'ACCEPTED', %s)
                    """,
                    (event_row_id, tenant_id, connector_id, external_event_id, payload_hash, observed),
                )
                raw_id, raw_inserted = self._insert_raw(cur, connector, record, observed)
                append_intel_audit(
                    conn, actor=f"webhook:{connector_id}", role_code=role_code,
                    action="webhook_accepted", target=connector_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "event_id": event_row_id,
                            "raw_id": raw_id, "raw_inserted": raw_inserted}, trace_id=trace_id,
                )
            conn.commit()
            return {
                "status": "ACCEPTED", "duplicate": False, "event_id": event_row_id,
                "connector_id": connector_id, "external_event_id": external_event_id,
                "payload_hash": payload_hash, "raw_id": raw_id, "raw_inserted": raw_inserted,
            }
        except AppError:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
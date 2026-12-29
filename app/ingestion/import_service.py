# -*- coding: utf-8 -*-
"""M5 authorized file import (scope=import_only) with progress, dead letters and retry."""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Any

from app.connectors.capabilities import DATA_DOMAIN_ENTITY
from app.connectors.ports import ConnectorRecord
from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import canonical_json, make_id, now_db, parse_iso_to_db, sha256_hex
from app.ingestion.service import IngestionService

ALLOWED_SCOPE = "import_only"


@dataclass(frozen=True)
class ParsedRow:
    line: int
    data: dict[str, Any] | None = None
    error: str | None = None


class ImportService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def _connect(self):
        return intel_connect(self.database, autocommit=False)

    # -- parsing ----------------------------------------------------------
    @staticmethod
    def parse_file(filename: str, content: bytes | str) -> list[ParsedRow]:
        try:
            text = content.decode("utf-8-sig") if isinstance(content, bytes) else str(content)
        except UnicodeDecodeError as exc:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "import file must be UTF-8") from exc
        name = str(filename or "").lower()
        if name.endswith((".jsonl", ".ndjson")):
            rows: list[ParsedRow] = []
            for line_no, line in enumerate(text.splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    parsed = json.loads(line)
                    if not isinstance(parsed, dict):
                        raise ValueError("row is not a JSON object")
                    rows.append(ParsedRow(line_no, parsed))
                except Exception as exc:
                    rows.append(ParsedRow(line_no, None, f"invalid JSON row: {exc}"))
            if not rows:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "import file has no rows")
            return rows
        if name.endswith(".csv"):
            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "CSV import missing header")
            required = {"entity_type", "external_id", "payload_json"}
            if not required.issubset(set(reader.fieldnames)):
                raise AppError(ErrorCode.INVALID_ARGUMENT, "CSV must contain entity_type, external_id, payload_json")
            rows = []
            for line_no, row in enumerate(reader, start=2):
                try:
                    payload = json.loads(row.get("payload_json") or "")
                    if not isinstance(payload, dict):
                        raise ValueError("payload_json must be an object")
                    data = {
                        "entity_type": row.get("entity_type"),
                        "external_id": row.get("external_id"),
                        "payload": payload,
                    }
                    for optional in ("source_updated_at", "as_of"):
                        if row.get(optional):
                            data[optional] = row.get(optional)
                    rows.append(ParsedRow(line_no, data))
                except Exception as exc:
                    rows.append(ParsedRow(line_no, None, f"invalid CSV row: {exc}"))
            if not rows:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "import file has no rows")
            return rows
        raise AppError(ErrorCode.INVALID_ARGUMENT, "unsupported import format (JSONL/CSV only)")

    @staticmethod
    def _validate_row(row: dict[str, Any], data_domain: str) -> ConnectorRecord:
        entity_type = str(row.get("entity_type") or "").strip()
        external_id = str(row.get("external_id") or "").strip()
        payload = row.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object")
        expected = DATA_DOMAIN_ENTITY.get(data_domain)
        if expected and entity_type != expected:
            raise ValueError(f"entity_type {entity_type!r} does not match domain {data_domain} ({expected})")
        for ts_key in ("source_updated_at", "as_of"):
            if row.get(ts_key) not in (None, ""):
                try:
                    parse_iso_to_db(row.get(ts_key))
                except Exception as exc:
                    raise ValueError(f"invalid {ts_key}: {exc}") from exc
        record = ConnectorRecord(
            entity_type=entity_type,
            external_id=external_id,
            payload=payload,
            source_updated_at=row.get("source_updated_at"),
            as_of=row.get("as_of"),
            cursor=None,
        )
        IngestionService._validate_record(record)
        return record

    # -- persistence helpers ---------------------------------------------
    @staticmethod
    def _row_to_job(row: dict[str, Any], *, idempotent: bool = False) -> dict[str, Any]:
        result = dict(row)
        errors = result.get("errors_json")
        if isinstance(errors, str):
            try:
                errors = json.loads(errors)
            except Exception:
                errors = []
        result["errors_json"] = errors or []
        for key in ("total_rows", "processed_rows", "inserted_rows", "unchanged_rows", "invalid_rows"):
            result[key] = int(result.get(key) or 0)
        if idempotent:
            result["idempotent"] = True
        return result

    @staticmethod
    def _insert_raw(cur, connector: dict[str, Any], record: ConnectorRecord, observed_at) -> bool:
        payload_hash = sha256_hex(canonical_json(record.payload))
        tenant_id, env_id, connector_id = connector["tenant_id"], connector["env_id"], connector["connector_id"]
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
            return False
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
        return True

    @staticmethod
    def _audit(conn, connector: dict[str, Any], job_id: str, action: str, detail: dict[str, Any],
               actor: str, role_code: str | None, trace_id: str | None) -> None:
        append_intel_audit(
            conn, actor=actor, role_code=role_code, action=action, target=job_id,
            detail={
                "tenant_id": connector["tenant_id"], "env_id": connector["env_id"],
                "connector_id": connector["connector_id"], "data_domain": connector["data_domain"],
                **detail,
            },
            trace_id=trace_id,
        )

    # -- public API -------------------------------------------------------
    def get_job(self, job_id: str, *, tenant_id: str | None = None, env_id: str | None = None) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM import_jobs WHERE job_id=%s", (job_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        if tenant_id is not None and row["tenant_id"] != tenant_id:
            return None
        if env_id is not None and row["env_id"] != env_id:
            return None
        return self._row_to_job(dict(row))

    def _load_authorized_connector(self, cur, connector_id: str, data_domain: str) -> dict[str, Any]:
        cur.execute("SELECT * FROM connectors WHERE connector_id=%s", (connector_id,))
        connector = cur.fetchone()
        if connector is None:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
        if connector["status"] != "ACTIVE":
            raise AppError(ErrorCode.CONNECTOR_DISABLED, f"connector not active: {connector_id}")
        caps = connector["capabilities_json"]
        if isinstance(caps, str):
            caps = json.loads(caps)
        if not caps.get("implemented") or data_domain not in caps.get("read_domains", []):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{connector['kind']} does not support domain {data_domain}")
        if not caps.get("import"):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{connector['kind']} import capability is not declared")
        cur.execute(
            """
            SELECT authority_id FROM connector_authority
            WHERE tenant_id=%s AND env_id=%s AND data_domain=%s AND connector_id=%s AND active=1
            """,
            (connector["tenant_id"], connector["env_id"], data_domain, connector_id),
        )
        if cur.fetchone() is None:
            raise AppError(ErrorCode.AUTHORITY_REQUIRED, f"connector {connector_id} is not authority for {data_domain}")
        result = dict(connector)
        result["data_domain"] = data_domain
        return result

    def import_file(
        self,
        connector_id: str,
        data_domain: str,
        filename: str,
        content: bytes | str,
        *,
        scope: str = ALLOWED_SCOPE,
        actor: str = "system",
        role_code: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        if scope != ALLOWED_SCOPE:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "import requires explicit scope='import_only'")
        raw_bytes = content if isinstance(content, bytes) else str(content).encode("utf-8")
        file_hash = sha256_hex(raw_bytes)
        conn = self._connect()
        retry_job_id: str | None = None
        try:
            with conn.cursor() as cur:
                connector = self._load_authorized_connector(cur, connector_id, data_domain)
                cur.execute(
                    "SELECT * FROM import_jobs WHERE connector_id=%s AND data_domain=%s AND file_hash=%s",
                    (connector_id, data_domain, file_hash),
                )
                existing = cur.fetchone()
            if existing is not None:
                job = dict(existing)
                if job["status"] == "COMPLETED":
                    return self._row_to_job(job, idempotent=True)
                if job["status"] in ("PENDING", "RUNNING"):
                    raise AppError(ErrorCode.IMPORT_CONFLICT, f"import job already running: {job['job_id']}")
                retry_job_id = job["job_id"]
            if retry_job_id is None:
                job_id = make_id("IMP-", connector_id, data_domain, file_hash)
                now = now_db()
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO import_jobs
                          (job_id, tenant_id, env_id, connector_id, data_domain, filename, file_hash,
                           scope_kind, status, total_rows, processed_rows, inserted_rows, unchanged_rows,
                           invalid_rows, errors_json, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'import_only', 'RUNNING',
                                0, 0, 0, 0, 0, '[]', %s, %s)
                        """,
                        (
                            job_id, connector["tenant_id"], connector["env_id"], connector_id,
                            data_domain, str(filename)[:160], file_hash, now, now,
                        ),
                    )
                    self._audit(conn, connector, job_id, "import_started",
                                {"filename": filename, "file_hash": file_hash, "scope": scope},
                                actor, role_code, trace_id)
                conn.commit()
        finally:
            conn.close()
        if retry_job_id is not None:
            return self.retry_job(retry_job_id, raw_bytes, actor=actor, role_code=role_code, trace_id=trace_id)
        return self._run_import(job_id, connector, filename, raw_bytes, actor, role_code, trace_id, retry=False)

    def retry_job(
        self,
        job_id: str,
        content: bytes | str,
        *,
        actor: str = "system",
        role_code: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        raw_bytes = content if isinstance(content, bytes) else str(content).encode("utf-8")
        file_hash = sha256_hex(raw_bytes)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM import_jobs WHERE job_id=%s", (job_id,))
                row = cur.fetchone()
                if row is None:
                    raise AppError(ErrorCode.NOT_FOUND, f"import job not found: {job_id}")
                if row["file_hash"] != file_hash:
                    raise AppError(ErrorCode.IMPORT_CONFLICT, "retry content does not match original file_hash")
                if row["status"] == "COMPLETED":
                    return self._row_to_job(dict(row), idempotent=True)
                if row["status"] == "RUNNING":
                    raise AppError(ErrorCode.IMPORT_CONFLICT, f"import job already running: {job_id}")
                connector = self._load_authorized_connector(cur, row["connector_id"], row["data_domain"])
                connector["data_domain"] = row["data_domain"]
                now = now_db()
                cur.execute(
                    """
                    UPDATE import_jobs
                    SET status='RUNNING', processed_rows=0, inserted_rows=0, unchanged_rows=0,
                        invalid_rows=0, errors_json='[]', updated_at=%s, finished_at=NULL
                    WHERE job_id=%s
                    """,
                    (now, job_id),
                )
                self._audit(conn, connector, job_id, "import_retry", {"file_hash": file_hash},
                            actor, role_code, trace_id)
            conn.commit()
        finally:
            conn.close()
        return self._run_import(job_id, connector, row["filename"], raw_bytes, actor, role_code, trace_id, retry=True)

    def _run_import(
        self,
        job_id: str,
        connector: dict[str, Any],
        filename: str,
        raw_bytes: bytes,
        actor: str,
        role_code: str | None,
        trace_id: str | None,
        *,
        retry: bool,
    ) -> dict[str, Any]:
        data_domain = connector["data_domain"]
        file_errors: list[dict[str, Any]] = []
        try:
            parsed_rows = self.parse_file(filename, raw_bytes)
        except AppError as exc:
            parsed_rows = []
            file_errors.append({"line": 0, "code": "FILE_PARSE_ERROR", "message": exc.message})
        except Exception as exc:
            parsed_rows = []
            file_errors.append({"line": 0, "code": "FILE_PARSE_ERROR", "message": str(exc)})

        total_rows = len(parsed_rows)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE import_jobs SET total_rows=%s, updated_at=%s WHERE job_id=%s",
                            (total_rows, now_db(), job_id))
            conn.commit()
            if file_errors:
                self._finish_job(conn, connector, job_id, "FAILED", 0, 0, 0, 0, file_errors, actor, role_code, trace_id)
                return self.get_job(job_id) or {}

            inserted = unchanged = invalid = processed = 0
            errors: list[dict[str, Any]] = []
            for idx, parsed in enumerate(parsed_rows, start=1):
                if parsed.error is not None:
                    invalid += 1
                    processed += 1
                    errors.append({"line": parsed.line, "code": "INVALID_ROW", "message": parsed.error})
                    with conn.cursor() as cur:
                        cur.execute(
                            """UPDATE import_jobs SET processed_rows=%s, inserted_rows=%s, unchanged_rows=%s,
                               invalid_rows=%s, errors_json=%s, updated_at=%s WHERE job_id=%s""",
                            (processed, inserted, unchanged, invalid, canonical_json(errors), now_db(), job_id),
                        )
                    conn.commit()
                    continue
                try:
                    record = self._validate_row(parsed.data or {}, data_domain)
                except Exception as exc:
                    invalid += 1
                    processed += 1
                    errors.append({"line": parsed.line, "code": "INVALID_ROW", "message": str(exc)})
                    with conn.cursor() as cur:
                        cur.execute(
                            """UPDATE import_jobs SET processed_rows=%s, inserted_rows=%s, unchanged_rows=%s,
                               invalid_rows=%s, errors_json=%s, updated_at=%s WHERE job_id=%s""",
                            (processed, inserted, unchanged, invalid, canonical_json(errors), now_db(), job_id),
                        )
                    conn.commit()
                    continue
                try:
                    with conn.cursor() as cur:
                        added = self._insert_raw(cur, connector, record, now_db())
                    if added:
                        inserted += 1
                    else:
                        unchanged += 1
                    processed += 1
                    with conn.cursor() as cur:
                        cur.execute(
                            """UPDATE import_jobs SET processed_rows=%s, inserted_rows=%s, unchanged_rows=%s,
                               invalid_rows=%s, errors_json=%s, updated_at=%s WHERE job_id=%s""",
                            (processed, inserted, unchanged, invalid, canonical_json(errors), now_db(), job_id),
                        )
                    conn.commit()
                except Exception as exc:
                    conn.rollback()
                    errors.append({"line": parsed.line, "code": "IMPORT_INTERRUPTED", "message": str(exc)[:200]})
                    status = "PARTIAL" if processed > 0 else "FAILED"
                    self._finish_job(conn, connector, job_id, status, processed, inserted, unchanged, invalid,
                                     errors, actor, role_code, trace_id)
                    raise
            valid = inserted + unchanged
            if invalid and valid == 0:
                status = "FAILED"
            elif invalid:
                status = "PARTIAL"
            else:
                status = "COMPLETED"
            self._finish_job(conn, connector, job_id, status, processed, inserted, unchanged, invalid,
                             errors, actor, role_code, trace_id)
        finally:
            conn.close()
        return self.get_job(job_id) or {}

    def _finish_job(self, conn, connector, job_id, status, processed, inserted, unchanged, invalid,
                    errors, actor, role_code, trace_id) -> None:
        now = now_db()
        action = {
            "COMPLETED": "import_completed",
            "PARTIAL": "import_partial",
            "FAILED": "import_failed",
        }.get(status, "import_partial")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE import_jobs
                SET status=%s, processed_rows=%s, inserted_rows=%s, unchanged_rows=%s,
                    invalid_rows=%s, errors_json=%s, updated_at=%s, finished_at=%s
                WHERE job_id=%s
                """,
                (status, processed, inserted, unchanged, invalid, canonical_json(errors), now, now, job_id),
            )
            self._audit(conn, connector, job_id, action, {
                "status": status, "processed_rows": processed, "inserted_rows": inserted,
                "unchanged_rows": unchanged, "invalid_rows": invalid,
            }, actor, role_code, trace_id)
        conn.commit()
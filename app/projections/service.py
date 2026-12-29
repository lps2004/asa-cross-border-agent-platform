# -*- coding: utf-8 -*-
"""Entity mapping + deterministic standard projections (M1 minimal slice)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pymysql.err import IntegrityError

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import canonical_json, format_db_iso, make_id, now_db
from app.quality.service import ENTITY_DOMAINS, insert_issue, is_stale, validate_entity


@dataclass(frozen=True)
class ProjectionBatchSummary:
    processed_raw: int
    projected: int
    existing: int
    issues_created: int
    issue_ids: tuple[str, ...]


class ProjectionService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    # -- mapping ----------------------------------------------------------
    def register_mapping(
        self,
        tenant_id: str,
        env_id: str,
        entity_type: str,
        canonical_id: str,
        source_system: str,
        external_id: str,
        mapping_version: str = "v1",
        created_at: datetime | None = None,
    ) -> str:
        if not all(isinstance(v, str) and v.strip() for v in (tenant_id, env_id, entity_type, canonical_id, source_system, external_id, mapping_version)):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "mapping fields must be non-empty strings")
        if entity_type not in ENTITY_DOMAINS:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported mapping entity_type: {entity_type}")
        if len(canonical_id) > 64 or len(external_id) > 96 or len(source_system) > 24 or len(mapping_version) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "mapping field length exceeded")
        map_id = make_id("MAP-", tenant_id, env_id, entity_type, source_system, external_id, mapping_version)
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT map_id, canonical_id, status FROM entity_maps
                    WHERE tenant_id=%s AND env_id=%s AND entity_type=%s
                      AND source_system=%s AND external_id=%s AND mapping_version=%s
                    """,
                    (tenant_id, env_id, entity_type, source_system, external_id, mapping_version),
                )
                existing = cur.fetchone()
                if existing is not None:
                    if existing["canonical_id"] == canonical_id and existing["status"] == "ACTIVE":
                        return existing["map_id"]
                    raise AppError(
                        ErrorCode.MAPPING_CONFLICT,
                        f"{entity_type}/{source_system}/{external_id} already mapped to {existing['canonical_id']}",
                    )
                cur.execute(
                    """
                    INSERT INTO entity_maps
                      (map_id, tenant_id, env_id, entity_type, canonical_id,
                       source_system, external_id, mapping_version, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE', %s)
                    """,
                    (
                        map_id, tenant_id, env_id, entity_type, canonical_id,
                        source_system, external_id, mapping_version, created_at or now_db(),
                    ),
                )
            conn.commit()
            return map_id
        except AppError:
            conn.rollback()
            raise
        except IntegrityError as exc:
            conn.rollback()
            raise AppError(ErrorCode.MAPPING_CONFLICT, f"mapping registration conflict: {exc}") from exc
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def find_mapping(
        self,
        tenant_id: str,
        env_id: str,
        entity_type: str,
        source_system: str,
        external_id: str,
        mapping_version: str = "v1",
    ) -> dict[str, Any] | None:
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT * FROM entity_maps
                    WHERE tenant_id=%s AND env_id=%s AND entity_type=%s
                      AND source_system=%s AND external_id=%s
                      AND mapping_version=%s AND status='ACTIVE'
                    """,
                    (tenant_id, env_id, entity_type, source_system, external_id, mapping_version),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return dict(row) if row else None


    def list_mappings(
        self,
        tenant_id: str,
        env_id: str,
        *,
        entity_type: str | None = None,
        source_system: str | None = None,
        canonical_id: str | None = None,
        mapping_version: str | None = None,
        statuses: tuple[str, ...] = ("ACTIVE",),
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM entity_maps WHERE tenant_id=%s AND env_id=%s"
        params: list[Any] = [tenant_id, env_id]
        if entity_type:
            sql += " AND entity_type=%s"
            params.append(entity_type)
        if source_system:
            sql += " AND source_system=%s"
            params.append(source_system)
        if canonical_id:
            sql += " AND canonical_id=%s"
            params.append(canonical_id)
        if mapping_version:
            sql += " AND mapping_version=%s"
            params.append(mapping_version)
        if statuses:
            sql += " AND status IN (" + ",".join(["%s"] * len(statuses)) + ")"
            params.extend(statuses)
        sql += " ORDER BY entity_type, source_system, external_id, mapping_version"
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    def update_mapping(
        self,
        tenant_id: str,
        env_id: str,
        entity_type: str,
        source_system: str,
        external_id: str,
        canonical_id: str,
        mapping_version: str,
        *,
        actor: str = "system",
        role_code: str | None = None,
        trace_id: str | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Write a new mapping version; old versions/projections stay immutable."""
        if not all(isinstance(v, str) and v.strip() for v in (tenant_id, env_id, entity_type, source_system, external_id, canonical_id, mapping_version)):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "mapping fields must be non-empty strings")
        if entity_type not in ENTITY_DOMAINS:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported mapping entity_type: {entity_type}")
        if len(canonical_id) > 64 or len(external_id) > 96 or len(source_system) > 24 or len(mapping_version) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "mapping field length exceeded")
        map_id = make_id("MAP-", tenant_id, env_id, entity_type, source_system, external_id, mapping_version)
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT map_id, canonical_id, status FROM entity_maps
                    WHERE tenant_id=%s AND env_id=%s AND entity_type=%s
                      AND source_system=%s AND external_id=%s AND mapping_version=%s
                    """,
                    (tenant_id, env_id, entity_type, source_system, external_id, mapping_version),
                )
                existing = cur.fetchone()
                if existing is not None:
                    if existing["canonical_id"] == canonical_id and existing["status"] == "ACTIVE":
                        return {"map_id": existing["map_id"], "mapping_version": mapping_version,
                                "canonical_id": canonical_id, "idempotent": True}
                    raise AppError(ErrorCode.MAPPING_CONFLICT, f"mapping version {mapping_version} already exists with another canonical_id")
                cur.execute(
                    """
                    SELECT map_id, mapping_version, canonical_id FROM entity_maps
                    WHERE tenant_id=%s AND env_id=%s AND entity_type=%s
                      AND source_system=%s AND external_id=%s
                    ORDER BY created_at, map_id
                    """,
                    (tenant_id, env_id, entity_type, source_system, external_id),
                )
                prior = [dict(r) for r in cur.fetchall()]
                if not prior:
                    raise AppError(ErrorCode.NOT_FOUND, "mapping source record not found for update")
                cur.execute(
                    """
                    INSERT INTO entity_maps
                      (map_id, tenant_id, env_id, entity_type, canonical_id,
                       source_system, external_id, mapping_version, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE', %s)
                    """,
                    (map_id, tenant_id, env_id, entity_type, canonical_id,
                     source_system, external_id, mapping_version, created_at or now_db()),
                )
                append_intel_audit(
                    conn, actor=actor, role_code=role_code, action="mapping_updated", target=map_id,
                    detail={
                        "tenant_id": tenant_id, "env_id": env_id, "entity_type": entity_type,
                        "source_system": source_system, "external_id": external_id,
                        "canonical_id": canonical_id, "mapping_version": mapping_version,
                        "previous_versions": [p["mapping_version"] for p in prior],
                    },
                    trace_id=trace_id,
                )
            conn.commit()
        except AppError:
            conn.rollback()
            raise
        except IntegrityError as exc:
            conn.rollback()
            raise AppError(ErrorCode.MAPPING_CONFLICT, f"mapping update conflict: {exc}") from exc
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"map_id": map_id, "mapping_version": mapping_version, "canonical_id": canonical_id, "idempotent": False}

    # -- projection -------------------------------------------------------
    def _project_raw_cur(
        self,
        cur,
        raw_id: str,
        mapping_version: str,
        projected_at: datetime,
    ) -> tuple[str, str | None, str | None, bool]:
        """Return (outcome, projection_id, issue_id, issue_created); outcome projected/existing/issue."""
        cur.execute(
            """
            SELECT r.*, c.kind AS source_system
            FROM raw_records r JOIN connectors c ON c.connector_id=r.connector_id
            WHERE r.raw_id=%s
            """,
            (raw_id,),
        )
        raw = cur.fetchone()
        if raw is None:
            raise AppError(ErrorCode.NOT_FOUND, f"raw record not found: {raw_id}")

        cur.execute("SELECT projection_id FROM standard_projections WHERE raw_id=%s", (raw_id,))
        existing = cur.fetchone()
        if existing is not None:
            return "existing", existing["projection_id"], None, False

        tenant_id, env_id = raw["tenant_id"], raw["env_id"]
        entity_type, external_id = raw["entity_type"], raw["external_id"]
        source_system = raw["source_system"]
        data_domain = ENTITY_DOMAINS.get(entity_type, entity_type)
        detail_base = {
            "raw_id": raw_id,
            "external_id": external_id,
            "entity_type": entity_type,
            "source_system": source_system,
            "mapping_version": mapping_version,
        }

        cur.execute(
            """
            SELECT canonical_id, map_id FROM entity_maps
            WHERE tenant_id=%s AND env_id=%s AND entity_type=%s
              AND source_system=%s AND external_id=%s
              AND mapping_version=%s AND status='ACTIVE'
            """,
            (tenant_id, env_id, entity_type, source_system, external_id, mapping_version),
        )
        mapping = cur.fetchone()
        if mapping is None:
            issue_id, created = insert_issue(
                cur,
                tenant_id=tenant_id, env_id=env_id, data_domain=data_domain,
                entity_type=entity_type, entity_id=external_id,
                issue_type="MISSING", severity="HIGH", status="OPEN",
                detail={**detail_base, "reason": "MAPPING_MISSING"},
                detected_at=projected_at, raw_id=raw_id,
            )
            return "issue", None, issue_id, created

        payload = json.loads(raw["payload_json"]) if isinstance(raw["payload_json"], str) else raw["payload_json"]
        finding = validate_entity(entity_type, payload)
        if finding is not None:
            issue_id, created = insert_issue(
                cur,
                tenant_id=tenant_id, env_id=env_id, data_domain=data_domain,
                entity_type=entity_type, entity_id=external_id,
                issue_type=finding.issue_type, severity=finding.severity, status="ISOLATED",
                detail={**detail_base, "reason": "VALIDATION_FAILED", "reasons": list(finding.reasons)},
                detected_at=projected_at, raw_id=raw_id,
            )
            return "issue", None, issue_id, created

        reference_time = raw["as_of"] or raw["observed_at"] or projected_at
        if is_stale(raw["source_updated_at"], reference_time):
            issue_id, created = insert_issue(
                cur,
                tenant_id=tenant_id, env_id=env_id, data_domain=data_domain,
                entity_type=entity_type, entity_id=external_id,
                issue_type="STALE", severity="HIGH", status="ISOLATED",
                detail={
                    **detail_base,
                    "reason": "SOURCE_STALE",
                    "source_updated_at": format_db_iso(raw["source_updated_at"]),
                    "as_of": format_db_iso(reference_time),
                    "max_age_hours": 48,
                },
                detected_at=projected_at, raw_id=raw_id,
            )
            return "issue", None, issue_id, created

        canonical_id = mapping["canonical_id"]
        projection_id = make_id("PRJ-", raw_id)
        data_json = {
            "canonical_id": canonical_id,
            "entity_type": entity_type,
            "source_system": source_system,
            "external_id": external_id,
            "mapping_version": mapping_version,
            "raw_id": raw_id,
            "connector_id": raw["connector_id"],
            "payload": payload,
        }
        try:
            cur.execute(
                """
                INSERT INTO standard_projections
                  (projection_id, tenant_id, env_id, raw_id, entity_type,
                   canonical_id, mapping_version, data_json, projected_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    projection_id, tenant_id, env_id, raw_id, entity_type,
                    canonical_id, mapping_version, canonical_json(data_json), projected_at,
                ),
            )
        except IntegrityError:
            cur.execute("SELECT projection_id FROM standard_projections WHERE raw_id=%s", (raw_id,))
            return "existing", cur.fetchone()["projection_id"], None, False
        return "projected", projection_id, None, False

    def project_raw(self, raw_id: str, mapping_version: str = "v1", projected_at: datetime | None = None) -> str | None:
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                _, projection_id, _, _ = self._project_raw_cur(cur, raw_id, mapping_version, projected_at or now_db())
            conn.commit()
            return projection_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def project_pending(
        self,
        tenant_id: str,
        env_id: str,
        *,
        connector_id: str | None = None,
        mapping_version: str = "v1",
        limit: int = 1000,
        projected_at: datetime | None = None,
    ) -> ProjectionBatchSummary:
        if not isinstance(limit, int) or limit < 1 or limit > 5000:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "limit must be 1..5000")
        sql = """
            SELECT r.raw_id
            FROM raw_records r
            JOIN (
                SELECT connector_id, entity_type, external_id, MAX(version) AS max_version
                FROM raw_records
                WHERE tenant_id=%s AND env_id=%s
                GROUP BY connector_id, entity_type, external_id
            ) lv
              ON lv.connector_id=r.connector_id
             AND lv.entity_type=r.entity_type
             AND lv.external_id=r.external_id
             AND lv.max_version=r.version
            LEFT JOIN standard_projections p ON p.raw_id=r.raw_id
            WHERE r.tenant_id=%s AND r.env_id=%s AND p.projection_id IS NULL
        """
        params: list[Any] = [tenant_id, env_id, tenant_id, env_id]
        if connector_id:
            sql += " AND r.connector_id=%s"
            params.append(connector_id)
        sql += " ORDER BY r.connector_id, r.entity_type, r.external_id LIMIT %s"
        params.append(limit)

        ts = projected_at or now_db()
        processed = projected = existing = issues_created = 0
        issue_ids: list[str] = []
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                raw_ids = [row["raw_id"] for row in cur.fetchall()]
                for raw_id in raw_ids:
                    processed += 1
                    outcome, _, issue_id, created = self._project_raw_cur(cur, raw_id, mapping_version, ts)
                    if outcome == "projected":
                        projected += 1
                    elif outcome == "existing":
                        existing += 1
                    if created and issue_id:
                        issues_created += 1
                        issue_ids.append(issue_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return ProjectionBatchSummary(
            processed_raw=processed,
            projected=projected,
            existing=existing,
            issues_created=issues_created,
            issue_ids=tuple(issue_ids),
        )
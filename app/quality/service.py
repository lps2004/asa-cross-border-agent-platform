# -*- coding: utf-8 -*-
"""Data quality rules and quality-center service (M1 minimal slice)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import canonical_json, format_db_iso, make_id, now_db

VALID_ORDER_STATUSES = ("PAID", "SHIPPED", "DELIVERED", "CANCELLED")
DEFAULT_STALE_HOURS = 48
ENTITY_DOMAINS = {
    "product": "catalog",
    "inventory": "inventory",
    "order": "orders",
    "customer": "customers",
    "shop": "shops",
    "warehouse": "warehouses",
    "finance_fee": "finance",
}


@dataclass(frozen=True)
class Finding:
    issue_type: str  # MISSING / CONFLICT / STALE / UNKNOWN
    severity: str  # LOW / MEDIUM / HIGH
    reasons: tuple[str, ...]


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_entity(entity_type: str, payload: Any) -> Finding | None:
    """Deterministic validation of a raw payload for one standard entity type."""
    if not isinstance(payload, dict):
        return Finding("MISSING", "HIGH", ("payload is not an object",))

    if entity_type == "product":
        missing: list[str] = []
        for key in ("title", "category", "warehouse_id", "supplier_id"):
            if not _non_empty_str(payload.get(key)):
                missing.append(f"missing/invalid {key}")
        if not _is_int(payload.get("unit_cost_cents")) or payload.get("unit_cost_cents") <= 0:
            missing.append("missing/invalid unit_cost_cents")
        return Finding("MISSING", "HIGH", tuple(missing)) if missing else None

    if entity_type == "inventory":
        missing = []
        if not _non_empty_str(payload.get("warehouse_id")):
            missing.append("missing/invalid warehouse_id")
        for key in ("on_hand_qty", "in_transit_qty", "reserved_qty"):
            if not _is_int(payload.get(key)) or payload.get(key) < 0:
                missing.append(f"missing/invalid {key}")
        for key in ("frozen_qty", "unusable_qty"):
            if key in payload and (not _is_int(payload.get(key)) or payload.get(key) < 0):
                missing.append(f"missing/invalid {key}")
        if missing:
            return Finding("MISSING", "HIGH", tuple(missing))
        if payload["reserved_qty"] > payload["on_hand_qty"]:
            return Finding("CONFLICT", "HIGH", ("reserved_qty > on_hand_qty",))
        locked = (
            payload["reserved_qty"] + int(payload.get("frozen_qty", 0)) + int(payload.get("unusable_qty", 0))
        )
        if locked > payload["on_hand_qty"]:
            return Finding("CONFLICT", "HIGH", ("reserved_qty + frozen_qty + unusable_qty > on_hand_qty",))
        return None

    if entity_type == "order":
        if not _non_empty_str(payload.get("customer_id")):
            return Finding("MISSING", "HIGH", ("missing/invalid customer_id",))
        status = payload.get("status")
        if not _non_empty_str(status):
            return Finding("MISSING", "HIGH", ("missing/invalid status",))
        if status not in VALID_ORDER_STATUSES:
            return Finding("UNKNOWN", "HIGH", (f"unknown order status: {status}",))
        missing = []
        for key in ("goods_cents", "discount_cents", "freight_cents", "paid_cents"):
            if not _is_int(payload.get(key)) or payload.get(key) < 0:
                missing.append(f"missing/invalid {key}")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            missing.append("missing/invalid items")
        else:
            for idx, item in enumerate(items):
                if not isinstance(item, dict) or not _non_empty_str(item.get("sku_id")):
                    missing.append(f"invalid items[{idx}].sku_id")
                    break
                if not _is_int(item.get("qty")) or item.get("qty") <= 0:
                    missing.append(f"invalid items[{idx}].qty")
                    break
                if not _is_int(item.get("unit_price_cents")) or item.get("unit_price_cents") < 0:
                    missing.append(f"invalid items[{idx}].unit_price_cents")
                    break
        if missing:
            return Finding("MISSING", "HIGH", tuple(missing))
        expected_paid = payload["goods_cents"] - payload["discount_cents"] + payload["freight_cents"]
        if payload["paid_cents"] != expected_paid:
            return Finding("CONFLICT", "HIGH", ("paid_cents != goods_cents - discount_cents + freight_cents",))
        return None

    if entity_type == "customer":
        if not _non_empty_str(payload.get("display_name")):
            return Finding("MISSING", "HIGH", ("missing/invalid display_name",))
        return None

    if entity_type == "shop":
        missing = []
        for key in ("shop_id", "shop_name", "channel"):
            if not _non_empty_str(payload.get(key)):
                missing.append(f"missing/invalid {key}")
        if "active" in payload and not isinstance(payload.get("active"), bool):
            missing.append("invalid active")
        return Finding("MISSING", "HIGH", tuple(missing)) if missing else None

    if entity_type == "warehouse":
        missing = []
        for key in ("warehouse_id", "name"):
            if not _non_empty_str(payload.get(key)):
                missing.append(f"missing/invalid {key}")
        if "active" in payload and not isinstance(payload.get("active"), bool):
            missing.append("invalid active")
        if "capacity_units" in payload and (not _is_int(payload.get("capacity_units")) or payload.get("capacity_units") < 0):
            missing.append("invalid capacity_units")
        return Finding("MISSING", "HIGH", tuple(missing)) if missing else None

    if entity_type == "finance_fee":
        missing = []
        for key in ("fee_id", "order_no", "fee_type", "currency"):
            if not _non_empty_str(payload.get(key)):
                missing.append(f"missing/invalid {key}")
        if not _is_int(payload.get("amount_cents")) or payload.get("amount_cents") < 0:
            missing.append("missing/invalid amount_cents")
        return Finding("MISSING", "HIGH", tuple(missing)) if missing else None

    return Finding("UNKNOWN", "HIGH", (f"unknown entity_type: {entity_type}",))


def is_stale(source_updated_at: datetime | None, reference_time: datetime | None, max_age_hours: int = DEFAULT_STALE_HOURS) -> bool:
    """Staleness is judged by fact time (source_updated_at), never observation/ingest time."""
    if source_updated_at is None:
        return True
    if reference_time is None:
        reference_time = now_db()
    return (reference_time - source_updated_at) > timedelta(hours=max_age_hours)


def issue_id_for(
    tenant_id: str, env_id: str, data_domain: str, entity_type: str,
    entity_id: str, issue_type: str, raw_id: str = "",
) -> str:
    return make_id("QI-", tenant_id, env_id, data_domain, entity_type, entity_id, issue_type, raw_id)


def insert_issue(
    cur,
    *,
    tenant_id: str,
    env_id: str,
    data_domain: str,
    entity_type: str,
    entity_id: str,
    issue_type: str,
    severity: str,
    status: str,
    detail: dict,
    detected_at: datetime | None = None,
    raw_id: str = "",
) -> tuple[str, bool]:
    issue_id = issue_id_for(tenant_id, env_id, data_domain, entity_type, entity_id, issue_type, raw_id)
    cur.execute(
        """
        INSERT INTO quality_issues
          (issue_id, tenant_id, env_id, data_domain, entity_type, entity_id,
           issue_type, severity, status, detected_at, resolved_at, detail_json)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s)
        ON DUPLICATE KEY UPDATE issue_id=issue_id
        """,
        (
            issue_id, tenant_id, env_id, data_domain, entity_type, entity_id,
            issue_type, severity, status, detected_at or now_db(), canonical_json(detail),
        ),
    )
    return issue_id, cur.rowcount == 1


class QualityService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def open_issue(
        self,
        tenant_id: str,
        env_id: str,
        data_domain: str,
        entity_type: str,
        entity_id: str,
        issue_type: str,
        severity: str = "HIGH",
        status: str = "OPEN",
        detail: dict | None = None,
        raw_id: str = "",
        detected_at: datetime | None = None,
    ) -> str:
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                issue_id, _ = insert_issue(
                    cur,
                    tenant_id=tenant_id, env_id=env_id, data_domain=data_domain,
                    entity_type=entity_type, entity_id=entity_id, issue_type=issue_type,
                    severity=severity, status=status, detail=detail or {},
                    detected_at=detected_at, raw_id=raw_id,
                )
            conn.commit()
            return issue_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def list_issues(
        self,
        tenant_id: str,
        env_id: str,
        *,
        statuses: tuple[str, ...] | None = None,
        data_domain: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM quality_issues WHERE tenant_id=%s AND env_id=%s"
        params: list[Any] = [tenant_id, env_id]
        if statuses:
            sql += " AND status IN (" + ",".join(["%s"] * len(statuses)) + ")"
            params.extend(statuses)
        if data_domain:
            sql += " AND data_domain=%s"
            params.append(data_domain)
        sql += " ORDER BY detected_at, issue_id"
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        finally:
            conn.close()
        result = []
        for row in rows:
            item = dict(row)
            if isinstance(item.get("detail_json"), str):
                item["detail_json"] = json.loads(item["detail_json"])
            result.append(item)
        return result

    def resolve_issue(
        self,
        issue_id: str,
        tenant_id: str | None = None,
        env_id: str | None = None,
        resolved_at: datetime | None = None,
        *,
        actor: str = "system",
        role_code: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM quality_issues WHERE issue_id=%s", (issue_id,))
                row = cur.fetchone()
                if row is None:
                    raise AppError(ErrorCode.NOT_FOUND, "quality issue not found")
                if tenant_id is not None and row["tenant_id"] != tenant_id:
                    raise AppError(ErrorCode.NOT_FOUND, "quality issue not found")
                if env_id is not None and row["env_id"] != env_id:
                    raise AppError(ErrorCode.NOT_FOUND, "quality issue not found")
                ts = resolved_at or now_db()
                cur.execute(
                    "UPDATE quality_issues SET status='RESOLVED', resolved_at=%s WHERE issue_id=%s",
                    (ts, issue_id),
                )
                cur.execute("SELECT * FROM quality_issues WHERE issue_id=%s", (issue_id,))
                updated = dict(cur.fetchone())
                append_intel_audit(
                    conn, actor=actor, role_code=role_code, action="quality_issue_resolved",
                    target=issue_id,
                    detail={
                        "tenant_id": row["tenant_id"], "env_id": row["env_id"],
                        "data_domain": row["data_domain"], "entity_type": row["entity_type"],
                        "entity_id": row["entity_id"], "issue_type": row["issue_type"],
                        "previous_status": row["status"], "status": "RESOLVED",
                    },
                    trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        if isinstance(updated.get("detail_json"), str):
            updated["detail_json"] = json.loads(updated["detail_json"])
        return updated

    def scan_freshness(
        self,
        tenant_id: str,
        env_id: str,
        *,
        data_domain: str | None = None,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        """Scan latest raw facts for staleness (>48h by source_updated_at) and isolate STALE issues."""
        ref = as_of or now_db()
        domains = {v: k for k, v in ENTITY_DOMAINS.items()}
        if data_domain:
            if data_domain not in domains:
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"unknown data_domain: {data_domain}")
            entity_types = [domains[data_domain]]
            domain_map = {domains[data_domain]: data_domain}
        else:
            entity_types = list(ENTITY_DOMAINS)
            domain_map = dict(ENTITY_DOMAINS)
        sql = """
            SELECT r.* FROM raw_records r
            JOIN (
                SELECT connector_id, entity_type, external_id, MAX(version) AS max_version
                FROM raw_records WHERE tenant_id=%s AND env_id=%s
                GROUP BY connector_id, entity_type, external_id
            ) lv ON lv.connector_id=r.connector_id AND lv.entity_type=r.entity_type
                 AND lv.external_id=r.external_id AND lv.max_version=r.version
            WHERE r.tenant_id=%s AND r.env_id=%s
        """
        params: list[Any] = [tenant_id, env_id, tenant_id, env_id]
        if len(entity_types) == 1:
            sql += " AND r.entity_type=%s"
            params.append(entity_types[0])
        conn = intel_connect(self.database, autocommit=False)
        scanned = 0
        stale = 0
        issue_ids: list[str] = []
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
                for raw in rows:
                    if raw["entity_type"] not in ENTITY_DOMAINS:
                        continue
                    scanned += 1
                    if not is_stale(raw["source_updated_at"], ref):
                        continue
                    stale += 1
                    dom = domain_map[raw["entity_type"]]
                    issue_id, _ = insert_issue(
                        cur,
                        tenant_id=tenant_id, env_id=env_id, data_domain=dom,
                        entity_type=raw["entity_type"], entity_id=raw["external_id"],
                        issue_type="STALE", severity="HIGH", status="ISOLATED",
                        detail={
                            "reason": "SOURCE_STALE_SCAN", "raw_id": raw["raw_id"],
                            "source_updated_at": format_db_iso(raw["source_updated_at"]),
                            "as_of": format_db_iso(ref), "max_age_hours": DEFAULT_STALE_HOURS,
                        },
                        detected_at=ref, raw_id=raw["raw_id"],
                    )
                    issue_ids.append(issue_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"scanned": scanned, "stale": stale, "issue_ids": sorted(set(issue_ids))}

    def coverage_report(
        self,
        tenant_id: str,
        env_id: str,
        data_domain: str | None = None,
        *,
        as_of: datetime | None = None,
        expected_ids: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Per-domain coverage over canonical IDs; missing IDs are never zero-filled."""
        ref = as_of or now_db()
        domains = {v: k for k, v in ENTITY_DOMAINS.items()}
        if data_domain is not None and data_domain not in domains:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unknown data_domain: {data_domain}")
        if expected_ids is not None and data_domain is None:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "expected_ids requires data_domain")
        target_domains = [data_domain] if data_domain else sorted(set(ENTITY_DOMAINS.values()))
        result: dict[str, Any] = {}
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                for dom in target_domains:
                    entity_type = domains[dom]
                    if expected_ids is not None:
                        expected = sorted({str(x) for x in expected_ids if str(x).strip()})
                    else:
                        cur.execute(
                            """SELECT DISTINCT canonical_id FROM entity_maps
                               WHERE tenant_id=%s AND env_id=%s AND entity_type=%s AND status='ACTIVE'""",
                            (tenant_id, env_id, entity_type),
                        )
                        expected = sorted({r["canonical_id"] for r in cur.fetchall()})
                    cur.execute(
                        """SELECT p.canonical_id, r.source_updated_at, r.observed_at, p.projected_at, p.projection_id
                           FROM standard_projections p JOIN raw_records r ON r.raw_id=p.raw_id
                           WHERE p.tenant_id=%s AND p.env_id=%s AND p.entity_type=%s
                           ORDER BY COALESCE(r.source_updated_at, r.observed_at, p.projected_at),
                                     r.observed_at, p.projected_at, p.projection_id""",
                        (tenant_id, env_id, entity_type),
                    )
                    latest: dict[str, dict[str, Any]] = {}
                    for row in cur.fetchall():
                        latest[row["canonical_id"]] = dict(row)
                    covered_set = set(latest)
                    covered_in_expected = [cid for cid in expected if cid in covered_set]
                    missing = sorted(set(expected) - covered_set)
                    stale_ids = sorted(
                        cid for cid in covered_in_expected
                        if is_stale(latest[cid]["source_updated_at"], ref)
                    )
                    latest_rows = [latest[cid] for cid in covered_in_expected]
                    source_times = [r["source_updated_at"] for r in latest_rows if r["source_updated_at"] is not None]
                    observed_times = [r["observed_at"] for r in latest_rows if r["observed_at"] is not None]
                    expected_count = len(expected)
                    covered_count = len(covered_in_expected)
                    report = {
                        "data_domain": dom,
                        "expected_count": expected_count,
                        "covered_count": covered_count,
                        "coverage_rate": round(covered_count / expected_count, 6) if expected_count else 0.0,
                        "missing_ids": missing,
                        "stale_ids": stale_ids,
                        "fresh": bool(covered_count > 0 and not stale_ids),
                        "last_source_updated_at": format_db_iso(max(source_times)) if source_times else None,
                        "last_observed_at": format_db_iso(max(observed_times)) if observed_times else None,
                    }
                    result[dom] = report
        finally:
            conn.close()
        return result[data_domain] if data_domain else result

    def blocking_issues(self, tenant_id: str, env_id: str) -> list[dict[str, Any]]:
        return self.list_issues(tenant_id, env_id, statuses=("OPEN", "ISOLATED"))

    def is_blocked(self, tenant_id: str, env_id: str) -> bool:
        return bool(self.blocking_issues(tenant_id, env_id))
# -*- coding: utf-8 -*-
"""Immutable analysis snapshots + deterministic metric semantic layer (M1)."""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from pymysql.err import IntegrityError

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.intel_db import intel_connect
from app.infrastructure.util import (
    canonical_json,
    format_db_iso,
    make_id,
    now_db,
    parse_iso_to_db,
    sha256_hex,
)
from app.metrics.definitions import METRIC_VERSION, RULE_VERSIONS, ensure_metric_definitions
from app.quality.service import ENTITY_DOMAINS, QualityService

QUANT = Decimal("0.000001")


def _quantize(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(QUANT)


def rule_version_sources() -> list[dict[str, str]]:
    """Rule and metric-layer version rows included in snapshot sources and hash."""
    entries = (
        ("supply", f"supply:{RULE_VERSIONS['supply']}", str(RULE_VERSIONS["supply"])),
        ("aftersales", f"aftersales:{RULE_VERSIONS['aftersales']}", str(RULE_VERSIONS["aftersales"])),
        ("metric_layer", f"metric_layer:{RULE_VERSIONS['metric_layer']}", str(RULE_VERSIONS["metric_layer"])),
    )
    return [
        {
            "source_type": "METRIC",
            "source_id": source_id,
            "source_version": version,
            "hash": sha256_hex(canonical_json({"rule": name, "version": version})),
        }
        for name, source_id, version in entries
    ]


def compute_snapshot_hash(
    *,
    tenant_id: str,
    env_id: str,
    as_of: str,
    version: int,
    sources: list[dict[str, Any]],
    metrics: list[dict[str, Any]],
) -> str:
    """Recomputable snapshot hash over source versions/hashes, as_of, rule/metric version and values."""
    norm_sources = sorted(
        (
            {
                "source_type": str(s["source_type"]),
                "source_id": str(s["source_id"]),
                "source_version": str(s["source_version"]),
                "hash": str(s["hash"]),
            }
            for s in sources
        ),
        key=lambda x: (x["source_type"], x["source_id"]),
    )
    norm_metrics = sorted(
        (
            {
                "metric_key": str(m["metric_key"]),
                "metric_version": str(m["metric_version"]),
                "dimension_key": str(m["dimension_key"]),
                "value": f"{_quantize(m['value']):.6f}",
                "unit": str(m["unit"]),
            }
            for m in metrics
        ),
        key=lambda x: (x["metric_key"], x["metric_version"], x["dimension_key"]),
    )
    payload = {
        "tenant_id": str(tenant_id),
        "env_id": str(env_id),
        "as_of": str(as_of),
        "version": int(version),
        "sources": norm_sources,
        "metrics": norm_metrics,
    }
    return sha256_hex(canonical_json(payload))


class SnapshotService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def _load_projection_rows(self, cur, tenant_id: str, env_id: str) -> list[dict[str, Any]]:
        cur.execute(
            """
            SELECT p.projection_id, p.raw_id, p.tenant_id, p.env_id, p.entity_type,
                   p.canonical_id, p.mapping_version, p.data_json, p.projected_at,
                   r.connector_id, r.version AS raw_version, r.observed_at, r.as_of,
                   r.source_updated_at, r.payload_hash AS raw_payload_hash,
                   c.kind AS connector_kind, c.status AS connector_status
            FROM standard_projections p
            JOIN raw_records r ON r.raw_id=p.raw_id
            JOIN connectors c ON c.connector_id=r.connector_id
            WHERE p.tenant_id=%s AND p.env_id=%s
            ORDER BY p.entity_type, p.canonical_id,
                     COALESCE(r.source_updated_at, r.observed_at, p.projected_at) DESC,
                     r.observed_at DESC, r.version DESC,
                     p.projected_at DESC, p.projection_id DESC
            """,
            (tenant_id, env_id),
        )
        rows = cur.fetchall()
        selected: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            key = (row["entity_type"], row["canonical_id"])
            if key not in selected:
                selected[key] = row
        return list(selected.values())

    @staticmethod
    def _assert_authority(cur, row: dict[str, Any]) -> str:
        domain = ENTITY_DOMAINS.get(row["entity_type"])
        if domain is None:
            raise AppError(ErrorCode.DATA_INCOMPLETE, f"unsupported projection entity_type: {row['entity_type']}")
        if row["connector_status"] != "ACTIVE":
            raise AppError(ErrorCode.AUTHORITY_REQUIRED, f"source connector disabled for projection {row['projection_id']}")
        cur.execute(
            """
            SELECT authority_id FROM connector_authority
            WHERE tenant_id=%s AND env_id=%s AND data_domain=%s
              AND connector_id=%s AND active=1
            """,
            (row["tenant_id"], row["env_id"], domain, row["connector_id"]),
        )
        auth = cur.fetchone()
        if auth is None:
            raise AppError(
                ErrorCode.AUTHORITY_REQUIRED,
                f"projection {row['projection_id']} source connector is not active authority for {domain}",
            )
        return auth["authority_id"]

    def build(
        self,
        tenant_id: str,
        env_id: str,
        as_of: str | datetime,
        *,
        version: int | None = None,
        created_at: datetime | None = None,
        require_coverage: bool = False,
    ) -> dict[str, Any]:
        as_of_db = parse_iso_to_db(as_of) if not isinstance(as_of, datetime) else as_of.replace(tzinfo=None)
        if as_of_db is None:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "as_of is required")
        if version is not None:
            if not isinstance(version, int) or isinstance(version, bool) or version < 1:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "version must be >= 1")
        ts = created_at or now_db()
        coverage = QualityService(self.database).coverage_report(tenant_id, env_id, as_of=as_of_db)
        if require_coverage:
            for dom, rep in coverage.items():
                if rep["expected_count"] > 0 and (rep["coverage_rate"] < 1.0 or not rep["fresh"]):
                    raise AppError(
                        ErrorCode.QUALITY_BLOCKED,
                        f"coverage/freshness gate failed for {dom}: coverage={rep['coverage_rate']} fresh={rep['fresh']}",
                    )
        conn = intel_connect(self.database, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT issue_id FROM quality_issues
                    WHERE tenant_id=%s AND env_id=%s AND status IN ('OPEN','ISOLATED')
                    LIMIT 1
                    """,
                    (tenant_id, env_id),
                )
                blocked = cur.fetchone()
                if blocked is not None:
                    raise AppError(
                        ErrorCode.QUALITY_BLOCKED,
                        f"quality issue {blocked['issue_id']} blocks snapshot build for {tenant_id}/{env_id}",
                    )

                if version is None:
                    cur.execute(
                        "SELECT COALESCE(MAX(version),0)+1 AS next_version FROM analysis_snapshots WHERE tenant_id=%s AND env_id=%s",
                        (tenant_id, env_id),
                    )
                    version = int(cur.fetchone()["next_version"])
                else:
                    cur.execute(
                        "SELECT snapshot_id FROM analysis_snapshots WHERE tenant_id=%s AND env_id=%s AND version=%s",
                        (tenant_id, env_id, version),
                    )
                    if cur.fetchone() is not None:
                        raise AppError(ErrorCode.SNAPSHOT_CONFLICT, f"snapshot version {version} already exists")

                rows = self._load_projection_rows(cur, tenant_id, env_id)
                if not rows:
                    raise AppError(ErrorCode.DATA_INCOMPLETE, f"no standard projections available for {tenant_id}/{env_id}")

                snapshot_id = make_id("SNP-", tenant_id, env_id, version)
                as_of_iso = format_db_iso(as_of_db)
                sources: list[dict[str, str]] = rule_version_sources()
                metrics: list[dict[str, Any]] = []
                inventory_lineage: list[dict[str, Any]] = []
                total_available = Decimal("0")

                for row in rows:
                    authority_id = self._assert_authority(cur, row)
                    data = json.loads(row["data_json"]) if isinstance(row["data_json"], str) else row["data_json"]
                    projection_hash = sha256_hex(canonical_json(data))
                    sources.append({
                        "source_type": "RAW_RECORD",
                        "source_id": row["raw_id"],
                        "source_version": f"v{row['raw_version']}",
                        "hash": row["raw_payload_hash"],
                    })
                    sources.append({
                        "source_type": "PROJECTION",
                        "source_id": row["projection_id"],
                        "source_version": f"{row['mapping_version']}:r{row['raw_version']}",
                        "hash": projection_hash,
                    })

                    if row["entity_type"] == "inventory":
                        payload = data.get("payload", {}) if isinstance(data, dict) else {}
                        on_hand = Decimal(str(payload["on_hand_qty"]))
                        reserved = Decimal(str(payload["reserved_qty"]))
                        in_transit = Decimal(str(payload["in_transit_qty"]))
                        available = max(Decimal("0"), on_hand - reserved) + in_transit
                        dimension = f"sku={row['canonical_id']}"
                        lineage = {
                            "projection_ids": [row["projection_id"]],
                            "raw_ids": [row["raw_id"]],
                            "source_system": row["connector_kind"],
                            "external_id": data.get("external_id"),
                            "canonical_id": row["canonical_id"],
                            "mapping_version": row["mapping_version"],
                            "authority_connector_id": row["connector_id"],
                            "authority_id": authority_id,
                        }
                        metrics.append({
                            "metric_key": "sku_on_hand_qty",
                            "metric_version": METRIC_VERSION,
                            "dimension_key": dimension,
                            "value": _quantize(on_hand),
                            "unit": "qty",
                            "lineage": {**lineage, "formula": "on_hand_qty"},
                        })
                        metrics.append({
                            "metric_key": "sku_available_qty",
                            "metric_version": METRIC_VERSION,
                            "dimension_key": dimension,
                            "value": _quantize(available),
                            "unit": "qty",
                            "lineage": {**lineage, "formula": "max(0, on_hand_qty - reserved_qty) + in_transit_qty"},
                        })
                        total_available += available
                        inventory_lineage.append({
                            "canonical_id": row["canonical_id"],
                            "projection_id": row["projection_id"],
                            "raw_id": row["raw_id"],
                        })

                if inventory_lineage:
                    metrics.append({
                        "metric_key": "inventory_available_total",
                        "metric_version": METRIC_VERSION,
                        "dimension_key": "",
                        "value": _quantize(total_available),
                        "unit": "qty",
                        "lineage": {
                            "formula": "sum(max(0, on_hand_qty - reserved_qty) + in_transit_qty)",
                            "projection_ids": sorted(x["projection_id"] for x in inventory_lineage),
                            "raw_ids": sorted(x["raw_id"] for x in inventory_lineage),
                            "sku_count": len(inventory_lineage),
                        },
                    })

                snapshot_hash = compute_snapshot_hash(
                    tenant_id=tenant_id, env_id=env_id, as_of=as_of_iso, version=version,
                    sources=sources, metrics=metrics,
                )

                ensure_metric_definitions(cur, ts)
                try:
                    cur.execute(
                        """
                        INSERT INTO analysis_snapshots
                          (snapshot_id, tenant_id, env_id, as_of, version, hash, status, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, 'BUILDING', %s)
                        """,
                        (snapshot_id, tenant_id, env_id, as_of_db, version, snapshot_hash, ts),
                    )
                except IntegrityError as exc:
                    raise AppError(ErrorCode.SNAPSHOT_CONFLICT, f"snapshot conflict: {exc}") from exc

                for source in sources:
                    cur.execute(
                        """
                        INSERT INTO snapshot_sources
                          (snapshot_id, source_type, source_id, source_version, hash)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (snapshot_id, source["source_type"], source["source_id"], source["source_version"], source["hash"]),
                    )

                for metric in metrics:
                    metric_value_id = make_id("MV-", snapshot_id, metric["metric_key"], metric["dimension_key"])
                    cur.execute(
                        """
                        INSERT INTO metric_values
                          (metric_value_id, snapshot_id, metric_key, metric_version,
                           dimension_key, value_decimal, unit, lineage_json, computed_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            metric_value_id, snapshot_id, metric["metric_key"], metric["metric_version"],
                            metric["dimension_key"], metric["value"], metric["unit"],
                            canonical_json(metric["lineage"]), ts,
                        ),
                    )

                cur.execute(
                    "UPDATE analysis_snapshots SET status='READY', hash=%s WHERE snapshot_id=%s AND status='BUILDING'",
                    (snapshot_hash, snapshot_id),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "snapshot READY transition failed")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        freshness = {
            "as_of": as_of_iso,
            "fresh": all(not rep["stale_ids"] for rep in coverage.values()),
            "stale_domains": sorted(dom for dom, rep in coverage.items() if rep["stale_ids"]),
            "domains": {
                dom: {
                    "fresh": rep["fresh"],
                    "stale_ids": rep["stale_ids"],
                    "last_source_updated_at": rep["last_source_updated_at"],
                    "last_observed_at": rep["last_observed_at"],
                }
                for dom, rep in coverage.items()
            },
        }
        return {
            "snapshot_id": snapshot_id,
            "tenant_id": tenant_id,
            "env_id": env_id,
            "as_of": as_of_iso,
            "version": version,
            "hash": snapshot_hash,
            "status": "READY",
            "source_count": len(sources),
            "metric_count": len(metrics),
            "coverage": coverage,
            "freshness": freshness,
        }

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM analysis_snapshots WHERE snapshot_id=%s", (snapshot_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, f"snapshot not found: {snapshot_id}")
        return dict(row)

    def load_sources(self, snapshot_id: str) -> list[dict[str, Any]]:
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT source_type, source_id, source_version, hash
                    FROM snapshot_sources WHERE snapshot_id=%s ORDER BY source_type, source_id
                    """,
                    (snapshot_id,),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    def load_metrics(
        self,
        snapshot_id: str,
        metric_key: str | None = None,
        *,
        role_code: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM metric_values WHERE snapshot_id=%s"
        params: list[Any] = [snapshot_id]
        if metric_key:
            sql += " AND metric_key=%s"
            params.append(metric_key)
        sql += " ORDER BY metric_key, dimension_key"
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
                if role_code and rows:
                    keys = sorted({r["metric_key"] for r in rows})
                    placeholders = ",".join(["%s"] * len(keys))
                    cur.execute(
                        f"SELECT metric_key, definition_json FROM metric_definitions WHERE metric_key IN ({placeholders}) AND active=1",
                        keys,
                    )
                    allowed = {}
                    for d in cur.fetchall():
                        definition = json.loads(d["definition_json"]) if isinstance(d["definition_json"], str) else d["definition_json"]
                        allowed[d["metric_key"]] = set(definition.get("allowed_roles", []))
                    for key in keys:
                        if role_code not in allowed.get(key, set()):
                            raise AppError(ErrorCode.ROLE_VIOLATION, f"role {role_code} cannot load metric {key}")
        finally:
            conn.close()
        result = []
        for row in rows:
            item = dict(row)
            if isinstance(item.get("lineage_json"), str):
                item["lineage_json"] = json.loads(item["lineage_json"])
            result.append(item)
        return result

    def verify_hash(self, snapshot_id: str) -> bool:
        conn = intel_connect(self.database, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM analysis_snapshots WHERE snapshot_id=%s", (snapshot_id,))
                snap = cur.fetchone()
                if snap is None:
                    raise AppError(ErrorCode.NOT_FOUND, f"snapshot not found: {snapshot_id}")
                cur.execute(
                    """
                    SELECT source_type, source_id, source_version, hash
                    FROM snapshot_sources WHERE snapshot_id=%s
                    """,
                    (snapshot_id,),
                )
                sources = [dict(r) for r in cur.fetchall()]
                cur.execute(
                    """
                    SELECT metric_key, metric_version, dimension_key, value_decimal, unit
                    FROM metric_values WHERE snapshot_id=%s
                    """,
                    (snapshot_id,),
                )
                metrics = [
                    {
                        "metric_key": r["metric_key"],
                        "metric_version": r["metric_version"],
                        "dimension_key": r["dimension_key"],
                        "value": r["value_decimal"],
                        "unit": r["unit"],
                    }
                    for r in cur.fetchall()
                ]
        finally:
            conn.close()
        expected = compute_snapshot_hash(
            tenant_id=snap["tenant_id"],
            env_id=snap["env_id"],
            as_of=format_db_iso(snap["as_of"]),
            version=int(snap["version"]),
            sources=sources,
            metrics=metrics,
        )
        return expected == snap["hash"]
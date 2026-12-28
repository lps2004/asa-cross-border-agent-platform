# -*- coding: utf-8 -*-
"""Seed M3 dev/test fixtures: M2 registry/knowledge + supply policy docs + READY snapshots/metrics.

Usage:
    python scripts/seed_m3.py            # dev + test
    python scripts/seed_m3.py --dev-only
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.fixtures import synthetic as F  # noqa: E402
from app.infrastructure.db import business_connect  # noqa: E402
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex  # noqa: E402
from app.knowledge import KnowledgeService  # noqa: E402
from app.metrics.definitions import METRIC_VERSION, ensure_metric_definitions  # noqa: E402
from app.metrics.service import compute_snapshot_hash  # noqa: E402
from scripts import seed_m2  # noqa: E402

VALID_FROM = "2026-12-01T00:00:00+08:00"
SUPPLY_DOC_TEXT = (
    "补货策略 SP-2026-12-v1：按未来 14 天预测需求、安全库存与在途库存计算补货建议。"
    "覆盖率低于 7 天分类为断货风险并使用空运（提前期 7 天），其余使用海运（提前期 30 天）。"
    "补货计划总成本不得超过预算上限 300000 分，超出预算必须拒绝生成提案。"
    "促销备货需计入促销日销量提升，安全库存按 5 天基础日需求计算。"
)
SUPPLY_DOCS = [
    {
        "doc_id": "DOC-SUP-T1", "tenant_id": "TNT-000001", "env_id": "ENV-000001",
        "title": "补货策略与预算说明（租户一）", "text": SUPPLY_DOC_TEXT,
    },
    {
        "doc_id": "DOC-SUP-T1S", "tenant_id": "TNT-000001", "env_id": "ENV-000002",
        "title": "补货策略与预算说明（租户一沙箱）", "text": SUPPLY_DOC_TEXT,
    },
    {
        "doc_id": "DOC-SUP-T2", "tenant_id": "TNT-000002", "env_id": "ENV-000003",
        "title": "补货策略与预算说明（租户二）", "text": SUPPLY_DOC_TEXT,
    },
]
SNAPSHOTS = [
    ("SNP-000001", "TNT-000001", "ENV-000001"),
    ("SNP-000002", "TNT-000002", "ENV-000003"),
]


def _snapshot_metrics() -> list[dict]:
    metrics: list[dict] = []
    total = 0
    for sku in F.SKU_IDS:
        on_hand, in_transit, reserved = F.SKU_INVENTORY[sku]
        available = max(0, on_hand - reserved) + in_transit
        total += available
        metrics.append({
            "metric_key": "sku_available_qty", "metric_version": METRIC_VERSION,
            "dimension_key": f"sku={sku}", "value": available, "unit": "qty",
        })
        metrics.append({
            "metric_key": "sku_on_hand_qty", "metric_version": METRIC_VERSION,
            "dimension_key": f"sku={sku}", "value": on_hand, "unit": "qty",
        })
    metrics.append({
        "metric_key": "inventory_available_total", "metric_version": METRIC_VERSION,
        "dimension_key": "", "value": total, "unit": "qty",
    })
    return metrics


def _seed_snapshot(database: str | None, snapshot_id: str, tenant_id: str, env_id: str) -> dict:
    metrics = _snapshot_metrics()
    sources = [{
        "source_type": "PROJECTION",
        "source_id": f"m3-seed:{tenant_id}:{env_id}",
        "source_version": "v1",
        "hash": sha256_hex(canonical_json({
            "tenant_id": tenant_id, "env_id": env_id,
            "inventory": {sku: list(v) for sku, v in F.SKU_INVENTORY.items()},
        })),
    }]
    snapshot_hash = compute_snapshot_hash(
        tenant_id=tenant_id, env_id=env_id, as_of=F.AS_OF, version=1,
        sources=sources, metrics=metrics,
    )
    now = now_db()
    conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT snapshot_id FROM analysis_snapshots WHERE tenant_id=%s AND env_id=%s AND version=1",
                (tenant_id, env_id),
            )
            existing = cur.fetchone()
            if existing is not None:
                return {"snapshot_id": existing["snapshot_id"], "created": False}
            ensure_metric_definitions(cur, now)
            cur.execute(
                "INSERT INTO analysis_snapshots (snapshot_id, tenant_id, env_id, as_of, version, hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,1,%s,'READY',%s)",
                (snapshot_id, tenant_id, env_id, F.AS_OF.replace("T", " ").replace("+08:00", ""), snapshot_hash, now),
            )
            for src in sources:
                cur.execute(
                    "INSERT INTO snapshot_sources (snapshot_id, source_type, source_id, source_version, hash) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (snapshot_id, src["source_type"], src["source_id"], src["source_version"], src["hash"]),
                )
            for m in metrics:
                mv_id = make_id("MV-", snapshot_id, m["metric_key"], m["dimension_key"])
                cur.execute(
                    "INSERT INTO metric_values (metric_value_id, snapshot_id, metric_key, metric_version, "
                    " dimension_key, value_decimal, unit, lineage_json, computed_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        mv_id, snapshot_id, m["metric_key"], m["metric_version"], m["dimension_key"],
                        m["value"], m["unit"],
                        canonical_json({"seed": "m3_fixture", "metric": m["metric_key"], "dimension": m["dimension_key"]}),
                        now,
                    ),
                )
    finally:
        conn.close()
    return {"snapshot_id": snapshot_id, "created": True, "metric_count": len(metrics), "hash": snapshot_hash}


def seed_m3_database(database: str | None = None) -> dict:
    m2 = seed_m2.seed_database(database)
    knowledge = KnowledgeService(database=database)
    docs = []
    for doc in SUPPLY_DOCS:
        res = knowledge.ingest_document(
            doc_id=doc["doc_id"], tenant_id=doc["tenant_id"], env_id=doc["env_id"],
            title=doc["title"], version=1, valid_from=VALID_FROM, valid_until=None,
            scope={}, text=doc["text"],
        )
        docs.append({"doc_id": res["doc_id"], "created": res["created"]})
    snapshots = [_seed_snapshot(database, *spec) for spec in SNAPSHOTS]
    return {
        "database": database or "dev", "tool_registry": m2["tool_registry"],
        "knowledge_docs": m2["knowledge_docs"] + docs, "snapshots": snapshots,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed M3 analysis fixtures")
    parser.add_argument("--dev-only", action="store_true")
    args = parser.parse_args()
    targets = [None] if args.dev_only else [None, "asa_intel_test"]
    for target in targets:
        print(seed_m3_database(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
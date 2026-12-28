# -*- coding: utf-8 -*-
"""Seed M2 registry and minimal knowledge documents (idempotent).

Usage:
    python scripts/seed_m2.py            # dev + test
    python scripts/seed_m2.py --dev-only
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.knowledge import KnowledgeService  # noqa: E402
from app.tools.registry import ToolRegistry  # noqa: E402

VALID_FROM = "2026-12-01T00:00:00+08:00"
DOCS = [
    {
        "doc_id": "DOC-RET-T1",
        "tenant_id": "TNT-000001",
        "env_id": "ENV-000001",
        "title": "跨境退换货政策（租户一）",
        "text": (
            "跨境退换货政策：商品签收后 15 天内可申请无理由退货，无理由退货要求商品未拆封。"
            "定制类与跨境直邮商品不支持无理由退货，质量问题、破损、错发可在签收后 7 天内申请，"
            "商家责任整单退款时退还运费。退款金额不得超过实付金额扣除已退款金额。"
        ),
    },
    {
        "doc_id": "DOC-RET-T1S",
        "tenant_id": "TNT-000001",
        "env_id": "ENV-000002",
        "title": "跨境退换货政策（租户一沙箱）",
        "text": (
            "沙箱退换货政策：商品签收后 15 天内可申请无理由退货，无理由退货要求商品未拆封。"
            "定制类与跨境直邮商品不支持无理由退货，质量问题、破损、错发可在签收后 7 天内申请。"
        ),
    },
    {
        "doc_id": "DOC-RET-T2",
        "tenant_id": "TNT-000002",
        "env_id": "ENV-000003",
        "title": "跨境退换货政策（租户二）",
        "text": (
            "租户二退换货政策：商品签收后 14 天内可申请无理由退货，无理由退货要求商品未拆封。"
            "质量问题可在签收后 7 天内申请退款，退款金额不得超过实付金额。"
        ),
    },
]


def seed_database(database: str | None) -> dict:
    registry = ToolRegistry(database=database)
    sync = registry.sync_defaults()
    knowledge = KnowledgeService(database=database)
    docs = []
    for doc in DOCS:
        result = knowledge.ingest_document(
            doc_id=doc["doc_id"],
            tenant_id=doc["tenant_id"],
            env_id=doc["env_id"],
            title=doc["title"],
            version=1,
            valid_from=VALID_FROM,
            valid_until=None,
            scope={},
            text=doc["text"],
        )
        docs.append({"doc_id": result["doc_id"], "created": result["created"]})
    return {"database": database or "dev", "tool_registry": sync, "knowledge_docs": docs}


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed M2 tool registry and minimal knowledge documents")
    parser.add_argument("--dev-only", action="store_true")
    args = parser.parse_args()
    targets = [None] if args.dev_only else [None, "asa_intel_test"]
    for target in targets:
        print(seed_database(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
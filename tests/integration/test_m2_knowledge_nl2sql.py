# -*- coding: utf-8 -*-
"""M2 integration tests: knowledge ingestion/retrieval and whitelisted NL2SQL sample."""
from __future__ import annotations

from datetime import datetime

import pytest

from app.domain.errors import AppError, ErrorCode
from app.knowledge import KnowledgeService, chunk_text, tokenize
from app.metrics.definitions import ensure_metric_definitions
from app.query.nl2sql import NL2SQLService, QueryContext
from tests.conftest import connect_root

TENANT = "TNT-000001"
ENV = "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


def test_tokenize_and_chunk_are_deterministic():
    assert "退货" in tokenize("退货政策")
    chunks = chunk_text("第一段退货政策。\n\n第二段质量问题。\n\n第三段最终销售。", max_chars=100)
    assert len(chunks) == 1
    chunks2 = chunk_text("甲" * 30 + "\n\n" + "乙" * 30, max_chars=20)
    assert len(chunks2) >= 3
    assert chunk_text("退货政策\n质量问题", max_chars=5) == ["退货政策", "质量问题"]


def test_knowledge_versions_validity_scope_and_immutability(m2_db):
    svc = KnowledgeService(database=m2_db)
    v1 = svc.ingest_document(
        doc_id="KD-001", tenant_id=TENANT, env_id=ENV, title="退货政策",
        version=1, valid_from="2026-11-01T00:00:00+08:00", valid_until="2026-12-01T00:00:00+08:00",
        scope={"roles": ["A01", "E01"]}, text="退货政策 v1：签收后15天内可申请质量问题退货。",
    )
    assert v1["created"] is True and v1["chunks"][0]["chunk_id"] == "KD-001:v1#c1"
    v2 = svc.ingest_document(
        doc_id="KD-001", tenant_id=TENANT, env_id=ENV, title="退货政策",
        version=2, valid_from="2026-12-01T00:00:00+08:00", valid_until=None,
        scope={"roles": ["A01", "E01"]}, text="退货政策 v2：无理由退货7天，质量问题15天，最终销售7天。",
    )
    assert v2["created"] is True and v2["chunks"][0]["citation"] == "KD-001:v2#c1"

    # idempotent same version + same content
    again = svc.ingest_document(
        doc_id="KD-001", tenant_id=TENANT, env_id=ENV, title="退货政策",
        version=2, valid_from="2026-12-01T00:00:00+08:00", valid_until=None,
        scope={"roles": ["A01", "E01"]}, text="退货政策 v2：无理由退货7天，质量问题15天，最终销售7天。",
    )
    assert again["created"] is False and again["chunks"] == v2["chunks"]
    # immutable version: different text same version rejected
    with pytest.raises(AppError) as err:
        svc.ingest_document(
            doc_id="KD-001", tenant_id=TENANT, env_id=ENV, title="退货政策",
            version=2, valid_from="2026-12-01T00:00:00+08:00", valid_until=None,
            scope={"roles": ["A01", "E01"]}, text="篡改后的 v2 内容",
        )
    assert err.value.code == ErrorCode.KNOWLEDGE_VERSION_CONFLICT

    # as_of selects only valid version v2 (v1 expired 12-01)
    hits = svc.search("退货政策 质量问题 15天", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A01")
    assert hits and all(h["version"] == 2 for h in hits)
    assert hits[0]["citation"] == "KD-001:v2#c1"
    # role scope filter
    assert svc.search("退货政策", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="X01") == []
    # tenant/env isolation
    assert svc.search("退货政策", tenant_id="TNT-000002", env_id=ENV, as_of=AS_OF, role_code="A01") == []
    assert svc.search("退货政策", tenant_id=TENANT, env_id="ENV-000002", as_of=AS_OF, role_code="A01") == []
    # archive removes doc from retrieval
    assert svc.archive_document("KD-001", TENANT, ENV) is True
    assert svc.search("退货政策", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A01") == []


def test_knowledge_warehouse_scope_and_agentic_rounds(m2_db):
    svc = KnowledgeService(database=m2_db)
    svc.ingest_document(
        doc_id="KD-002", tenant_id=TENANT, env_id=ENV, title="补货预算",
        version=1, valid_from="2026-12-01T00:00:00+08:00", valid_until=None,
        scope={"roles": ["A01", "A03"], "warehouses": ["WH-US-01"]},
        text="仓库补货审批：WH-US-01 的补货计划预算上限为 300000 分。",
    )
    ok = svc.search("仓库补货预算", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A03",
                    scope_warehouses=["WH-US-01"])
    assert len(ok) == 1 and ok[0]["doc_id"] == "KD-002"
    other = svc.search("仓库补货预算", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A03",
                       scope_warehouses=["WH-DE-01"])
    assert other == []
    # agentic retrieval stops after 1 round on hit; max 2 rounds on miss
    one = svc.agentic_retrieve("仓库补货预算", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
                               role_code="A03", scope_warehouses=["WH-US-01"])
    assert one["rounds"] == 1 and one["sufficient"] is True and one["gaps"] == []
    miss = svc.agentic_retrieve("火星殖民许可证", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
                                role_code="A03", scope_warehouses=["WH-US-01"], max_rounds=2)
    assert miss["rounds"] == 2 and miss["sufficient"] is False and miss["gaps"] == ["NO_EVIDENCE"]
    with pytest.raises(AppError) as err:
        svc.agentic_retrieve("x", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, max_rounds=3)
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    with pytest.raises(AppError) as err:
        svc.search("退货政策", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, retrieval_mode="vector")
    assert err.value.code == ErrorCode.RETRIEVAL_MODE_UNSUPPORTED


def _seed_nl2sql_fixture(db: str, snapshot_id: str = "SNP-TEST-0001") -> None:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            now = datetime(2026, 12, 28, 12, 0, 0)
            ensure_metric_definitions(cur, now)
            cur.execute(
                "INSERT INTO analysis_snapshots "
                "(snapshot_id, tenant_id, env_id, as_of, version, hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,'READY',%s)",
                (snapshot_id, TENANT, ENV, now, 1, "a" * 64, now),
            )
            values = [
                ("MV-TEST-0001", snapshot_id, "sku_available_qty", "v1", "sku=SKU-1001", "12.000000", "qty"),
                ("MV-TEST-0002", snapshot_id, "sku_available_qty", "v1", "sku=SKU-1002", "8.000000", "qty"),
                ("MV-TEST-0003", snapshot_id, "inventory_available_total", "v1", "", "20.000000", "qty"),
            ]
            for mv_id, sid, mkey, mver, dim, val, unit in values:
                cur.execute(
                    "INSERT INTO metric_values "
                    "(metric_value_id, snapshot_id, metric_key, metric_version, dimension_key, "
                    "value_decimal, unit, lineage_json, computed_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,'{}',%s)",
                    (mv_id, sid, mkey, mver, dim, val, unit, now),
                )
    finally:
        conn.close()


def test_nl2sql_whitelist_compile_execute_and_lineage(m2_db):
    _seed_nl2sql_fixture(m2_db)
    svc = NL2SQLService(database=m2_db)
    ctx = QueryContext(tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-TEST-0001")

    total = svc.execute("查询 SNP-TEST-0001 的可用库存", ctx)
    assert total.plan.metric == "sku_available_qty"
    assert total.rows == ({"dimension": "", "value": "20.000000", "unit": "qty"},)
    assert total.citations == ("sql:lineage:sku_available_qty",)
    assert total.lineage["formula_text"].startswith("max(0, on_hand_qty")
    assert total.lineage["tables"] == ["analysis_snapshots", "metric_values"]
    assert total.compiled.sql.lstrip().upper().startswith("SELECT")
    assert ";" not in total.compiled.sql

    by_sku = svc.execute("按SKU 查 SNP-TEST-0001 的可用库存", ctx)
    assert by_sku.plan.dimensions == ("sku_id",)
    assert [r["dimension"] for r in by_sku.rows] == ["SKU-1001", "SKU-1002"]
    assert [r["value"] for r in by_sku.rows] == ["12.000000", "8.000000"]

    one_sku = svc.execute("查询 SNP-TEST-0001 中 SKU-1001 的可用库存", ctx)
    assert one_sku.plan.filters["sku_id"] == "SKU-1001"
    assert one_sku.rows == ({"dimension": "", "value": "12.000000", "unit": "qty"},)
    # user-provided value is bound as parameter, never inlined into SQL text
    assert "SKU-1001" not in one_sku.compiled.sql
    assert "SKU-1001" not in one_sku.compiled.params

    avg = svc.execute("按SKU 查 SNP-TEST-0001 的平均可用库存", ctx)
    assert avg.plan.aggregation == "AVG"
    assert [r["value"] for r in avg.rows] == ["12.000000", "8.000000"]

    in_window = svc.execute("查询 SNP-TEST-0001 2026-12-28 到 2026-12-28 的可用库存", ctx)
    assert len(in_window.rows) == 1
    out_window = svc.execute("查询 SNP-TEST-0001 2026-12-01 到 2026-12-27 的可用库存", ctx)
    assert out_window.rows == ()


def test_nl2sql_rejects_injection_cross_tenant_unknown_metric_and_dimension(m2_db):
    _seed_nl2sql_fixture(m2_db)
    svc = NL2SQLService(database=m2_db)
    ctx = QueryContext(tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-TEST-0001")
    for bad in (
        "SELECT * FROM orders",
        "查询可用库存; DROP TABLE metric_values",
        "查询 TNT-000002 在 SNP-TEST-0001 的可用库存",
        "查询所有租户在 SNP-TEST-0001 的可用库存",
        "查询 SNP-TEST-0001 的利润",
        "按仓库查询 SNP-TEST-0001 的可用库存",
    ):
        with pytest.raises(AppError) as err:
            svc.execute(bad, ctx)
        assert err.value.code in {ErrorCode.INVALID_ARGUMENT, ErrorCode.FORBIDDEN}, bad
    with pytest.raises(AppError) as err:
        svc.execute("查询可用库存", QueryContext(tenant_id=TENANT, env_id=ENV))
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    # Cross-tenant snapshot id is not visible (RLS-like WHERE tenant_id fixed).
    other = svc.execute("查询 SNP-OTHER-0001 的可用库存", ctx)
    assert other.rows == ()
# -*- coding: utf-8 -*-
"""UAT-24: tenant/env/role/scope isolation primitives and audit redaction."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pymysql
import pytest

from app.domain.enums import PlatformRole
from app.domain.errors import AppError, ErrorCode
from app.governance.audit import REDACTED, append_intel_audit, sanitize_audit
from app.governance.cache import ScopedCache
from app.governance.scope import ScopeContext, filter_by_scope, require_scope
from app.governance.worker import InMemoryScopedQueue
from app.identity.service import IdentityService
from app.knowledge import KnowledgeService
from app.query.nl2sql import NL2SQLService, QueryContext
from app.quality.service import QualityService
from app.tools.gateway import _sanitize
from tests.conftest import connect_root

ROOT = Path(__file__).resolve().parents[2]
T1, T2 = "TNT-000001", "TNT-000002"
E1, E3 = "ENV-000001", "ENV-000003"
AS_OF = "2026-12-28T12:00:00+08:00"


@pytest.fixture(scope="module", autouse=True)
def seeded_fixtures():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "seed_fixtures.py"), "--env", "test"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _seed_nl2sql(db: str) -> None:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            now = "2026-12-28 12:00:00.000"
            for sid, tenant, env, h, mv, val in (
                ("SNP-UAT24-T1", T1, E1, "a" * 64, "MV-UAT24-T1", "20.000000"),
                ("SNP-UAT24-T2", T2, E3, "b" * 64, "MV-UAT24-T2", "30.000000"),
            ):
                cur.execute(
                    "INSERT INTO analysis_snapshots (snapshot_id, tenant_id, env_id, as_of, version, hash, status, created_at) "
                    "VALUES (%s,%s,%s,%s,1,%s,'READY',%s)",
                    (sid, tenant, env, now, h, now),
                )
                cur.execute(
                    "INSERT INTO metric_values (metric_value_id, snapshot_id, metric_key, metric_version, dimension_key, "
                    "value_decimal, unit, lineage_json, computed_at) VALUES (%s,%s,'sku_available_qty','v1','',%s,'qty','{}',%s)",
                    (mv, sid, val, now),
                )
    finally:
        conn.close()


def test_identity_nine_roles_exact_and_cross_tenant(m5_db):
    svc = IdentityService(database=m5_db)
    conn = connect_root(m5_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT role_code FROM user_grants WHERE tenant_id=%s", (T1,))
            roles = {row[0] for row in cur.fetchall()}
    finally:
        conn.close()
    assert roles == {r.value for r in PlatformRole}
    assert len(roles) == 9

    admin = svc.load_principal(T1, "U-1001")
    assert admin is not None and admin.has_role(PlatformRole.ADMIN)
    for role in PlatformRole:
        assert svc.can(admin, role) is (role is PlatformRole.ADMIN), role
    assert not svc.can(admin, PlatformRole.ADMIN, tenant_id=T2)
    with pytest.raises(AppError) as err:
        svc.require(admin, PlatformRole.ADMIN, tenant_id=T2)
    assert err.value.code == ErrorCode.FORBIDDEN
    assert svc.load_principal(T2, "U-1001") is None

    analyst = svc.load_principal(T1, "U-1003")
    assert analyst is not None
    assert svc.can(analyst, PlatformRole.ANALYST, shop_id="SHOP-US-01")
    assert not svc.can(analyst, PlatformRole.ANALYST, shop_id="SHOP-DE-01")


def test_scope_cache_worker_and_uniform_not_found(m5_db):
    scope_t1 = ScopeContext(tenant_id=T1, env_id=E1, role_code="ANALYST")
    scope_t2 = ScopeContext(tenant_id=T2, env_id=E3, role_code="ANALYST")

    with pytest.raises(AppError) as e1:
        require_scope(scope_t1, tenant_id=T2)
    with pytest.raises(AppError) as e2:
        require_scope(scope_t1, env_id=E3)
    assert e1.value.code == ErrorCode.NOT_FOUND
    assert e2.value.code == ErrorCode.NOT_FOUND
    assert e2.value.message == e1.value.message == "resource not found"

    wh_scope = ScopeContext(
        tenant_id=T1, env_id=E1, role_code="BUYER", allowed_warehouses=("WH-US-01",),
    )
    assert wh_scope.allows(warehouse_id="WH-US-01")
    assert not wh_scope.allows(warehouse_id="WH-DE-01")
    with pytest.raises(AppError) as err:
        require_scope(wh_scope, warehouse_id="WH-DE-01")
    assert err.value.code == ErrorCode.FORBIDDEN

    rows = [
        {"id": 1, "tenant_id": T1, "env_id": E1, "warehouse_id": "WH-US-01"},
        {"id": 2, "tenant_id": T1, "env_id": E1, "warehouse_id": "WH-DE-01"},
        {"id": 3, "tenant_id": T2, "env_id": E3, "warehouse_id": "WH-US-01"},
        {"id": 4, "tenant_id": T1, "env_id": E3, "warehouse_id": "WH-US-01"},
    ]
    assert [r["id"] for r in filter_by_scope(rows, wh_scope)] == [1]

    cache = ScopedCache()
    cache.set(scope_t1, "same-key", "v1")
    assert cache.get(scope_t1, "same-key") == "v1"
    assert cache.get(scope_t2, "same-key") is None
    assert cache.get(ScopeContext(tenant_id=T1, env_id=E1, role_code="BUYER"), "same-key") is None
    candies = ScopeContext(
        tenant_id=T1, env_id=E1, role_code="ANALYST", shop_id="SHOP-US-01",
        warehouse_id="WH-US-01", customer_id="CUST-001",
    )
    cache.set(candies, "same-key", "scoped")
    assert cache.get(candies, "same-key") == "scoped"
    for other_scope in (
        ScopeContext(tenant_id=T1, env_id=E1, role_code="ANALYST", shop_id="SHOP-DE-01",
                     warehouse_id="WH-US-01", customer_id="CUST-001"),
        ScopeContext(tenant_id=T1, env_id=E1, role_code="ANALYST", shop_id="SHOP-US-01",
                     warehouse_id="WH-DE-01", customer_id="CUST-001"),
        ScopeContext(tenant_id=T1, env_id=E1, role_code="ANALYST", shop_id="SHOP-US-01",
                     warehouse_id="WH-US-01", customer_id="CUST-002"),
        scope_t2,
    ):
        assert cache.get(other_scope, "same-key") is None

    queue = InMemoryScopedQueue()
    job = queue.enqueue(T1, E1, {"kind": "sync"})
    assert queue.claim(T2, E3, "worker-t2") is None
    assert queue.claim(T1, E3, "worker-e3") is None
    claimed = queue.claim(T1, E1, "worker-t1")
    assert claimed is not None and claimed.job_id == job.job_id and claimed.claimed_by == "worker-t1"
    assert queue.get(job.job_id, T2, E3) is None
    assert queue.get(job.job_id, T1, E1) is job
    assert queue.complete(job.job_id, T2, E3) is False
    assert queue.complete(job.job_id, T1, E1) is True
    assert queue.claim(T1, E1, "worker-t1b") is None  # no duplicate claim

    qsvc = QualityService(database=m5_db)
    missing_exc = None
    with pytest.raises(AppError) as err:
        qsvc.resolve_issue("QI-NOT-EXIST", tenant_id=T2, env_id=E3)
    missing_exc = err.value
    assert missing_exc.code == ErrorCode.NOT_FOUND
    conn = connect_root(m5_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO quality_issues (issue_id, tenant_id, env_id, data_domain, entity_type, entity_id, "
                "issue_type, severity, status, detected_at, detail_json) VALUES "
                "('QI-UAT24-001',%s,%s,'inventory','sku','SKU-UAT24','MISSING','HIGH','OPEN','2026-12-28 12:00:00','{}')",
                (T1, E1),
            )
    finally:
        conn.close()
    with pytest.raises(AppError) as err2:
        qsvc.resolve_issue("QI-UAT24-001", tenant_id=T2, env_id=E3)
    assert err2.value.code == ErrorCode.NOT_FOUND
    assert err2.value.message == missing_exc.message == "quality issue not found"


def test_nl2sql_cross_tenant_env_and_scope_denied(m5_db):
    _seed_nl2sql(m5_db)
    svc = NL2SQLService(database=m5_db)
    ctx = QueryContext(tenant_id=T1, env_id=E1, snapshot_id="SNP-UAT24-T1", role_code="ANALYST")
    ok = svc.execute("查询 SNP-UAT24-T1 的可用库存", ctx)
    assert ok.rows == ({"dimension": "", "value": "20.000000", "unit": "qty"},)

    for bad in ("查询 TNT-000002 的可用库存", "查询 ENV-000003 的可用库存", "查询所有租户的可用库存"):
        with pytest.raises(AppError) as err:
            svc.execute(bad, ctx)
        assert err.value.code == ErrorCode.FORBIDDEN, bad

    # Cross-tenant or cross-env snapshot ids return no rows and never leak other tenant data.
    assert svc.execute("查询 SNP-UAT24-T2 的可用库存", ctx).rows == ()
    assert svc.execute(
        "查询 SNP-UAT24-T1 的可用库存",
        QueryContext(tenant_id=T1, env_id="ENV-000002", snapshot_id="SNP-UAT24-T1"),
    ).rows == ()

    escalated = QueryContext(
        tenant_id=T1, env_id=E1, snapshot_id="SNP-UAT24-T1",
        warehouse_id="WH-DE-01", allowed_warehouses=("WH-US-01",),
    )
    with pytest.raises(AppError) as err:
        svc.execute("查询 SNP-UAT24-T1 的可用库存", escalated)
    assert err.value.code == ErrorCode.FORBIDDEN
    # Even an allowed dimension cannot be silently ignored; it fails closed.
    allowed = QueryContext(
        tenant_id=T1, env_id=E1, snapshot_id="SNP-UAT24-T1",
        warehouse_id="WH-US-01", allowed_warehouses=("WH-US-01",),
    )
    with pytest.raises(AppError) as err:
        svc.execute("查询 SNP-UAT24-T1 的可用库存", allowed)
    assert err.value.code == ErrorCode.INVALID_ARGUMENT


def test_knowledge_search_filters_tenant_env_shop_warehouse_customer(m5_db):
    svc = KnowledgeService(database=m5_db)
    base = dict(
        version=1, valid_from="2026-12-01T00:00:00+08:00", valid_until=None,
        title="退货政策",
    )
    svc.ingest_document(
        doc_id="KD-UAT24-US", tenant_id=T1, env_id=E1,
        scope={"roles": ["ANALYST"], "shops": ["SHOP-US-01"], "warehouses": ["WH-US-01"],
               "customers": ["CUST-001"]},
        text="退货政策：US 仓库签收后15天内可申请质量问题退货。", **base,
    )
    svc.ingest_document(
        doc_id="KD-UAT24-DE", tenant_id=T1, env_id=E1,
        scope={"roles": ["ANALYST"], "shops": ["SHOP-DE-01"]},
        text="退货政策：DE 仓库签收后15天内可申请质量问题退货。", **base,
    )
    svc.ingest_document(
        doc_id="KD-UAT24-T2", tenant_id=T2, env_id=E3,
        scope={"roles": ["ANALYST"]},
        text="退货政策：第二租户签收后15天内可申请质量问题退货。", **base,
    )
    hits = svc.search(
        "退货政策 质量问题", tenant_id=T1, env_id=E1, as_of=AS_OF, role_code="ANALYST",
        scope_warehouses=["WH-US-01"], scope_shops=["SHOP-US-01"], scope_customers=["CUST-001"],
    )
    assert [h["doc_id"] for h in hits] == ["KD-UAT24-US"]
    assert svc.search(
        "退货政策 质量问题", tenant_id=T1, env_id=E1, as_of=AS_OF, role_code="ANALYST",
        scope_warehouses=["WH-US-01"], scope_shops=["SHOP-US-01"], scope_customers=["CUST-002"],
    ) == []
    de_hits = svc.search(
        "退货政策 质量问题", tenant_id=T1, env_id=E1, as_of=AS_OF, role_code="ANALYST",
        scope_warehouses=["WH-US-01"], scope_shops=["SHOP-DE-01"], scope_customers=[],
    )
    assert [h["doc_id"] for h in de_hits] == ["KD-UAT24-DE"]
    # Tenant/env isolation in retrieval despite matching query text.
    t2_hits = svc.search(
        "退货政策 质量问题", tenant_id=T2, env_id=E3, as_of=AS_OF, role_code="ANALYST",
    )
    assert [h["doc_id"] for h in t2_hits] == ["KD-UAT24-T2"]
    assert svc.search(
        "退货政策 质量问题", tenant_id=T1, env_id=E3, as_of=AS_OF, role_code="ANALYST",
    ) == []
    # agentic_retrieve carries the same scope filters.
    agent = svc.agentic_retrieve(
        "退货政策 质量问题", tenant_id=T1, env_id=E1, as_of=AS_OF, role_code="ANALYST",
        scope_warehouses=["WH-US-01"], scope_shops=["SHOP-US-01"], scope_customers=["CUST-001"],
    )
    assert [h["doc_id"] for h in agent["hits"]] == ["KD-UAT24-US"]


def test_audit_redaction_preserves_trace_and_append_only(m5_db):
    trace = "uat24-audit-redaction-trace"
    conn = connect_root(m5_db)
    try:
        append_intel_audit(
            conn, actor="U-1001", role_code="ADMIN", action="uat24_redaction_test",
            target="TGT-UAT24",
            detail={
                "tenant_id": T1, "env_id": E1, "trace_id": trace,
                "secret": "s3cr3t", "token": "tok-123", "password": "pw-123",
                "api_key": "key-123", "email": "alice@example.com", "phone": "13800000000",
                "customer_name": "张三", "address": "深圳南山",
                "nested": {"customer_name": "李四", "ok": 1},
                "case_ref": "CASE-1",
            },
            trace_id=trace,
        )
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("SELECT audit_id, detail_json, trace_id FROM audit_log WHERE trace_id=%s", (trace,))
            row = cur.fetchone()
        assert row is not None and row["trace_id"] == trace
        detail = json.loads(row["detail_json"])
        for key in ("secret", "token", "password", "api_key", "email", "phone", "customer_name", "address"):
            assert detail[key] == REDACTED, key
        assert detail["nested"]["customer_name"] == REDACTED
        assert detail["nested"]["ok"] == 1
        assert detail["trace_id"] == trace
        assert detail["case_ref"] == "CASE-1"
        # Append-only triggers still reject UPDATE and DELETE.
        conn.autocommit(False)
        with conn.cursor() as cur:
            with pytest.raises(pymysql.err.OperationalError) as upd:
                cur.execute("UPDATE audit_log SET action='tamper' WHERE audit_id=%s", (row["audit_id"],))
            assert "INTEL_AUDIT_APPEND_ONLY" in str(upd.value)
            with pytest.raises(pymysql.err.OperationalError) as dele:
                cur.execute("DELETE FROM audit_log WHERE audit_id=%s", (row["audit_id"],))
            assert "INTEL_AUDIT_APPEND_ONLY" in str(dele.value)
        conn.rollback()
    finally:
        conn.close()

    # ToolGateway reuses the same sensitive-key rules as the central sanitizer.
    raw = {
        "phone": "13800000000", "recipient": "x", "address": "y", "detail": "z",
        "secret": "a", "token": "b", "password": "c", "api_key": "d",
        "email": "e@example.com", "customer_name": "张三", "trace_id": trace,
    }
    sanitized = _sanitize(raw)
    for key in ("phone", "recipient", "address", "detail", "secret", "token", "password", "api_key", "email", "customer_name"):
        assert sanitized[key] == REDACTED, key
    assert sanitized["trace_id"] == trace
    assert sanitize_audit({"secret": "x", "trace_id": trace}) == {"secret": REDACTED, "trace_id": trace}
# -*- coding: utf-8 -*-
"""M8 security: Cypher guard, scope re-check and timeout normalization."""
from __future__ import annotations

import pytest

from app.domain.errors import AppError, ErrorCode
from app.graph.client import Neo4jGraphReader, verify_scope
from app.graph.guard import assert_read_only_cypher


@pytest.mark.parametrize("cypher", [
    "CREATE (n:SKU {sku_id:'X'}) RETURN n",
    "MATCH (n:SKU) SET n.title='x' RETURN n",
    "MATCH (n:SKU) DETACH DELETE n",
    "MERGE (n:SKU {sku_id:'X'}) RETURN n",
    "MATCH (n) RETURN n; DROP INDEX x",
    "LOAD CSV FROM 'file:///x' AS row RETURN row",
])
def test_guard_rejects_write_and_multi_statement_cypher(cypher):
    with pytest.raises(AppError) as exc:
        assert_read_only_cypher(cypher)
    assert exc.value.code == ErrorCode.CYPHER_WRITE_FORBIDDEN


@pytest.mark.parametrize("cypher", [
    "CALL dbms.components() YIELD name RETURN name",
    "CALL apoc.cypher.run('MATCH (n) RETURN n', {}) YIELD value RETURN value",
    "MATCH (n) RETURN db.labels()",
    "MATCH (n) RETURN customFunc(n)",
])
def test_guard_rejects_procedures_and_non_whitelisted_functions(cypher):
    with pytest.raises(AppError) as exc:
        assert_read_only_cypher(cypher)
    assert exc.value.code == ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED


def test_guard_accepts_parameterized_read_template():
    q = (
        "MATCH (s:SKU {tenant_id:$tenant_id, env_id:$env_id, snapshot_id:$snapshot_id, key:$key})"
        "-[:SUPPLIED_BY]->(sup:Supplier) RETURN s.entity_id AS sku_id, sup.entity_id AS supplier_id "
        "ORDER BY supplier_id LIMIT $limit"
    )
    assert assert_read_only_cypher(q) == q


def test_scope_recheck_rejects_cross_tenant_snapshot_and_warehouse():
    ok = {"kind": "node", "labels": ["SKU"], "properties": {
        "tenant_id": "T1", "env_id": "E1", "snapshot_id": "S1", "warehouse_id": "WH-1", "sku_id": "SKU-1"}}
    verify_scope(ok, tenant_id="T1", env_id="E1", snapshot_id="S1", allowed_warehouses={"WH-1"})
    bad_tenant = {"properties": dict(ok["properties"], tenant_id="T2")}
    with pytest.raises(AppError) as exc:
        verify_scope(bad_tenant, tenant_id="T1", env_id="E1", snapshot_id="S1")
    assert exc.value.code == ErrorCode.CROSS_TENANT_FORBIDDEN
    bad_snap = {"properties": dict(ok["properties"], snapshot_id="S2")}
    with pytest.raises(AppError) as exc:
        verify_scope(bad_snap, tenant_id="T1", env_id="E1", snapshot_id="S1")
    assert exc.value.code == ErrorCode.SNAPSHOT_MISMATCH
    with pytest.raises(AppError) as exc:
        verify_scope(ok, tenant_id="T1", env_id="E1", snapshot_id="S1", allowed_warehouses={"WH-2"})
    assert exc.value.code == ErrorCode.CROSS_TENANT_FORBIDDEN


class _SlowRecord(dict):
    def keys(self):
        return list(super().keys())


class _SlowResult:
    def __iter__(self):
        import time
        time.sleep(0.05)
        yield _SlowRecord(x=1)


class _SlowTx:
    def run(self, cypher, params, timeout=None):
        return _SlowResult()


class _SlowSession:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute_read(self, work):
        return work(_SlowTx())


class _SlowDriver:
    def session(self, **kwargs):
        return _SlowSession()


def test_client_enforces_timeout_and_hides_credentials():
    # Timeout is normalized to TOOL_TIMEOUT without exposing URI/secret text.
    cfg = type("Cfg", (), {
        "database": "neo4j", "password": "reader-secret", "write_password": "writer-secret",
        "admin_password": "admin-secret",
    })()
    reader = Neo4jGraphReader(cfg, driver=_SlowDriver(), timeout_s=0.001)
    with pytest.raises(AppError) as exc:
        reader.read("RETURN 1 AS x")
    assert exc.value.code == ErrorCode.TOOL_TIMEOUT
    assert "secret" not in str(exc.value)
    # Guard rejects write before touching any driver.
    with pytest.raises(AppError) as exc:
        reader.read("CREATE (n:SKU) RETURN n")
    assert exc.value.code == ErrorCode.CYPHER_WRITE_FORBIDDEN
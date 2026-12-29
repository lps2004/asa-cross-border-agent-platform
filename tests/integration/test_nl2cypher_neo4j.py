# -*- coding: utf-8 -*-
"""M8 integration: NL2Cypher on real Neo4j projection (canonical seed), audit and scope."""
from __future__ import annotations

import json

import pytest
from neo4j import GraphDatabase

from app.domain.errors import AppError, ErrorCode
from app.graph.config import Neo4jConfig
from app.graph.projection import _delete_snapshot_graph, build_projection, ensure_indexes
from app.query.nl2cypher import NL2CypherService, QueryContext
from tests.conftest import connect_root

SNAP = "SNP-000001"


@pytest.fixture()
def projected(m3_db, m4_env):
    cfg = Neo4jConfig.from_env()
    drv = GraphDatabase.driver(cfg.uri, auth=(cfg.write_user, cfg.write_password))
    _delete_snapshot_graph(drv, cfg.database, SNAP)
    conn = connect_root(m3_db)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM graph_projections WHERE snapshot_id=%s", (SNAP,))
    finally:
        conn.close()
    ensure_indexes(config=cfg)
    build_projection(SNAP, database=m3_db, config=cfg)
    try:
        yield {"db": m3_db, "cfg": cfg}
    finally:
        _delete_snapshot_graph(drv, cfg.database, SNAP)
        conn = connect_root(m3_db)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM graph_projections WHERE snapshot_id=%s", (SNAP,))
        finally:
            conn.close()
        drv.close()


def _ctx(**kw):
    base = dict(tenant_id="TNT-000001", env_id="ENV-000001", snapshot_id=SNAP,
                user_id="U-1003", trace_id="TRACE-NL2C")
    base.update(kw)
    return QueryContext(**base)


def test_queries_return_real_paths_with_citations_and_provenance(projected):
    with NL2CypherService(database=projected["db"], config=projected["cfg"]) as svc:
        out = svc.query("查询 SKU-1001 的供应商", _ctx())
        assert out["status"] == "EXECUTED" and len(out["paths"]) == 1
        path = out["paths"][0]
        assert path["citation"] == f"graph:{SNAP}:path:1" and path["hops"] == 1
        ids = [n["id"] for n in path["nodes"]]
        assert "SKU-1001" in ids and any(i.startswith("SUP-") for i in ids)
        sup_node = next(n for n in path["nodes"] if n["label"] == "Supplier")
        assert sup_node["source"]["table"] == "suppliers" and len(sup_node["source"]["row_hash"]) == 64
        assert out["citations"] == [path["citation"]]
        assert out["plan"]["intent"] == "SKU_SUPPLIERS"

        wh = svc.query("SKU-1001 在哪个仓库", _ctx())
        assert any(n["id"] == "WH-US-01" for n in wh["paths"][0]["nodes"])
        orders = svc.query("SKU-1001 关联哪些订单", _ctx())
        assert orders["status"] == "EXECUTED" and len(orders["paths"]) >= 1
        assert any(n["label"] == "SalesOrder" for n in orders["paths"][0]["nodes"])

        with pytest.raises(AppError) as exc:
            svc.query("查询 SKU-9999 的供应商", _ctx())
        assert exc.value.code == ErrorCode.NO_PATH_FOUND

    conn = connect_root(projected["db"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT detail_json FROM audit_log WHERE action='graph_query' AND trace_id=%s",
                        ("TRACE-NL2C",))
            details = [json.loads(r[0]) for r in cur.fetchall()]
    finally:
        conn.close()
    rows = {}
    for d in details:
        rows[(d.get("status"), d.get("error_code"))] = rows.get((d.get("status"), d.get("error_code")), 0) + 1
    assert rows.get(("EXECUTED", None), 0) >= 3
    assert rows.get(("REJECTED", "NO_PATH_FOUND"), 0) >= 1


def test_scope_and_snapshot_fail_closed(projected):
    with NL2CypherService(database=projected["db"], config=projected["cfg"]) as svc:
        # Out-of-scope warehouse filter hides the SKU path (no leak, no path found).
        with pytest.raises(AppError) as exc:
            svc.query("查询 SKU-1001 的供应商", _ctx(allowed_warehouses=("WH-EU-02",)))
        assert exc.value.code == ErrorCode.NO_PATH_FOUND
        with pytest.raises(AppError) as exc:
            svc.query("查询 SKU-1001 的供应商", _ctx(snapshot_id="SNP-000002"))
        assert exc.value.code == ErrorCode.CROSS_TENANT_FORBIDDEN
        # Snapshot 2 belongs to tenant 2, so snapshot mismatch vs caller gets rejected before graph access.
        with pytest.raises(AppError) as exc:
            svc.query("查询 SKU-1001 的供应商", _ctx(snapshot_id="SNP-NOT-READY"))
        assert exc.value.code == ErrorCode.GRAPH_NOT_READY
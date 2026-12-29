# -*- coding: utf-8 -*-
"""M8 integration: real Neo4j snapshot graph projection for canonical test seed."""
from __future__ import annotations

import pytest
from neo4j import GraphDatabase

from app.domain.errors import AppError, ErrorCode
from app.graph.config import Neo4jConfig
from app.graph.projection import (
    _delete_snapshot_graph,
    build_projection,
    collect_graph,
    ensure_indexes,
    projection_status,
)
from scripts.seed_m3 import seed_m3_database
from tests.conftest import connect_root

SNAPSHOT = "SNP-000001"


@pytest.fixture()
def graph_env(m3_db, m4_env):
    cfg = Neo4jConfig.from_env()
    drv = GraphDatabase.driver(cfg.uri, auth=(cfg.write_user, cfg.write_password))
    _delete_snapshot_graph(drv, cfg.database, SNAPSHOT)
    conn = connect_root(m3_db)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM graph_projections WHERE snapshot_id=%s", (SNAPSHOT,))
    finally:
        conn.close()
    try:
        yield {"intel": m3_db, "cfg": cfg, "driver": drv}
    finally:
        _delete_snapshot_graph(drv, cfg.database, SNAPSHOT)
        conn = connect_root(m3_db)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM graph_projections WHERE snapshot_id=%s", (SNAPSHOT,))
        finally:
            conn.close()
        drv.close()


def test_projection_build_idempotent_ready_hash_counts_and_no_fake_purchase_orders(graph_env):
    cfg = graph_env["cfg"]
    ensure_indexes(config=cfg)
    first = build_projection(SNAPSHOT, database=graph_env["intel"], config=cfg)
    second = build_projection(SNAPSHOT, database=graph_env["intel"], config=cfg)
    assert first["status"] == "READY" and second["status"] == "READY"
    assert first["hash"] == second["hash"] and first["node_count"] == second["node_count"]
    assert first["label_counts"]["PurchaseOrder"] == 0
    # Counts must equal canonical source tables (no synthetic entities).
    conn = connect_root(graph_env["intel"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, hash, node_count, edge_count FROM graph_projections WHERE snapshot_id=%s", (SNAPSHOT,))
            row = cur.fetchone()
    finally:
        conn.close()
    assert row[0] == "READY" and row[1] == first["hash"] and row[2] == first["node_count"]
    assert projection_status(SNAPSHOT, database=graph_env["intel"])["edge_count"] == first["edge_count"]
    with graph_env["driver"].session(database=cfg.database) as session:
        n = session.run("MATCH (n {snapshot_id:$sid}) RETURN count(n) AS c", sid=SNAPSHOT).single()["c"]
        e = session.run("MATCH ()-[r {snapshot_id:$sid}]->() RETURN count(r) AS c", sid=SNAPSHOT).single()["c"]
        labels = {r["l"] for r in session.run("MATCH (n {snapshot_id:$sid}) RETURN DISTINCT labels(n)[0] AS l", sid=SNAPSHOT)}
    assert n == first["node_count"] and e == first["edge_count"]
    assert labels <= {"Tenant", "Environment", "Warehouse", "Supplier", "SKU", "PurchaseOrder", "SalesOrder"}
    assert "PurchaseOrder" not in labels
    assert {"Warehouse", "Supplier", "SKU", "SalesOrder"} <= labels


def test_projection_requires_ready_snapshot_and_failure_cleans_partial_graph(graph_env, monkeypatch):
    with pytest.raises(AppError) as exc:
        build_projection("SNP-NOT-EXIST", database=graph_env["intel"], config=graph_env["cfg"])
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND

    import app.graph.projection as projection_mod

    built = build_projection(SNAPSHOT, database=graph_env["intel"], config=graph_env["cfg"])
    assert built["status"] == "READY"

    # Inject failure after the graph write started; partial snapshot nodes must be cleaned up and row FAILED.
    original_upsert = projection_mod._upsert_projection_row

    def boom(database, snapshot_id, *, status, hash_value, node_count, edge_count):
        if status == "READY":
            raise RuntimeError("simulated failure")
        return original_upsert(database, snapshot_id, status=status, hash_value=hash_value,
                               node_count=node_count, edge_count=edge_count)

    monkeypatch.setattr(projection_mod, "_upsert_projection_row", boom)
    with pytest.raises(AppError) as exc:
        build_projection(SNAPSHOT, database=graph_env["intel"], config=graph_env["cfg"])
    assert exc.value.code == ErrorCode.GRAPH_BUILD_FAILED
    monkeypatch.setattr(projection_mod, "_upsert_projection_row", original_upsert)
    assert projection_status(SNAPSHOT, database=graph_env["intel"])["status"] == "FAILED"
    with graph_env["driver"].session(database=graph_env["cfg"].database) as session:
        assert session.run("MATCH (n {snapshot_id:$sid}) RETURN count(n) AS c", sid=SNAPSHOT).single()["c"] == 0
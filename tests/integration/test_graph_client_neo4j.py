# -*- coding: utf-8 -*-
"""M8 integration: guarded reader over real Neo4j + post-query scope verification."""
from __future__ import annotations

import pytest
from neo4j import GraphDatabase

from app.domain.errors import AppError, ErrorCode
from app.graph.client import Neo4jGraphReader, verify_scope
from app.graph.config import Neo4jConfig

SNAP = "SNP-CLIENT-TEST"


@pytest.fixture()
def temp_graph_node():
    cfg = Neo4jConfig.from_env()
    drv = GraphDatabase.driver(cfg.uri, auth=(cfg.write_user, cfg.write_password))
    with drv.session(database=cfg.database) as session:
        session.run("MERGE (n:SKU {tenant_id:$t, env_id:$e, snapshot_id:$s, key:$k}) "
                    "SET n.sku_id='SKU-T', n.warehouse_id='WH-T', n.source_table='skus'",
                    t="T1", e="E1", s=SNAP, k="SKU:SKU-T").consume()
    try:
        yield cfg
    finally:
        with drv.session(database=cfg.database) as session:
            session.run("MATCH (n {snapshot_id:$s}) DETACH DELETE n", s=SNAP).consume()
        drv.close()


def test_guarded_reader_returns_scoped_node_and_rechecks_scope(temp_graph_node):
    cfg = temp_graph_node
    with Neo4jGraphReader(cfg, timeout_s=2.0) as reader:
        res = reader.read(
            "MATCH (n:SKU {tenant_id:$tenant_id, env_id:$env_id, snapshot_id:$snapshot_id}) "
            "RETURN n ORDER BY n.key LIMIT 5",
            {"tenant_id": "T1", "env_id": "E1", "snapshot_id": SNAP},
        )
        assert res["row_count"] == 1 and res["truncated"] is False
        node = res["rows"][0]["n"]
        assert node["labels"] == ["SKU"] and node["properties"]["sku_id"] == "SKU-T"
        verify_scope(res["rows"], tenant_id="T1", env_id="E1", snapshot_id=SNAP, allowed_warehouses={"WH-T"})
        with pytest.raises(AppError) as exc:
            reader.read("CREATE (n:SKU) RETURN n")
        assert exc.value.code == ErrorCode.CYPHER_WRITE_FORBIDDEN
        with pytest.raises(AppError) as exc:
            verify_scope(res["rows"], tenant_id="T1", env_id="E1", snapshot_id=SNAP, allowed_warehouses={"WH-OTHER"})
        assert exc.value.code == ErrorCode.CROSS_TENANT_FORBIDDEN


def test_reader_can_use_its_own_account(temp_graph_node):
    cfg = temp_graph_node
    reader = Neo4jGraphReader(cfg)
    try:
        out = reader.read("RETURN 1 AS ok")
        assert out["rows"] == [{"ok": 1}]
    finally:
        reader.close()
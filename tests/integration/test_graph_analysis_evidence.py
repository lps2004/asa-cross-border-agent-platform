# -*- coding: utf-8 -*-
"""M8 integration: GRAPH analysis runs A01->A02(graph)->A07->A08 on real Neo4j projection."""
from __future__ import annotations

import json

import pytest
from neo4j import GraphDatabase

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.graph.config import Neo4jConfig
from app.graph.projection import _delete_snapshot_graph, build_projection, ensure_indexes
from tests.conftest import connect_root

SNAP = "SNP-000001"


@pytest.fixture()
def graph_env(m3_db, m4_env):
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
        yield {"db": m3_db, "cfg": cfg, "driver": drv}
    finally:
        _delete_snapshot_graph(drv, cfg.database, SNAP)
        conn = connect_root(m3_db)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM graph_projections WHERE snapshot_id=%s", (SNAP,))
        finally:
            conn.close()
        drv.close()


def _request(analysis_id: str) -> AnalysisRequest:
    return AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="查询 SKU-1001 到供应商的关系路径", warehouse_id="WH-US-01",
        sku_ids=("SKU-1001",), scope_warehouses=("WH-US-01",), mode="rule", analysis_id=analysis_id,
    )


def test_graph_scene_completes_with_graph_evidence_query_audit_and_report_citation(graph_env):
    db = graph_env["db"]
    engine = AnalysisEngine(database=db)
    res = engine.run(_request("ANL-M8-GRAPH-001"))
    assert res.status == "COMPLETED", (res.status, res.error_code)
    assert res.error_code is None
    assert res.report_id is not None

    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='ANALYSIS_REPORT'", (res.analysis_id,))
            report = json.loads(cur.fetchone()[0])
            assert "图关系" in report["title"] and report["findings"] == []
            assert f"graph:{SNAP}:path:1" in report["citations"]
            assert any("图路径" in f for f in report["facts"])
            cur.execute("SELECT claim_type, claim_text, evidence_ids_json FROM report_claims WHERE report_id=%s ORDER BY seq", (res.report_id,))
            claims = cur.fetchall()
            assert any(c[0] == "FACT" and "图路径" in c[1] and c[2] != "[]" for c in claims)
            cur.execute("SELECT source_type, source_id FROM evidence_refs WHERE analysis_id=%s", (res.analysis_id,))
            ev = cur.fetchall()
            assert any(r[0] == "GRAPH" and r[1].startswith(f"graph:{SNAP}:path:") for r in ev)
            cur.execute("SELECT query_type, status, error_code, row_count, plan_json FROM query_audits WHERE analysis_id=%s", (res.analysis_id,))
            audits = cur.fetchall()
            assert audits and all(a[0] == "CYPHER" and a[1] == "EXECUTED" and a[2] is None and a[3] >= 1 for a in audits)
            plan = json.loads(audits[-1][4])
            assert plan["intent"] == "SKU_SUPPLIERS" and plan["anchor_id"] == "SKU-1001"
            cur.execute("SELECT kind, payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='EVIDENCE_BUNDLE'", (res.analysis_id,))
            bundle = json.loads(cur.fetchone()[1])
            graph_items = [it for it in bundle["items"] if it["type"] == "GRAPH"]
            assert graph_items and graph_items[0]["citation"] == f"graph:{SNAP}:path:1"
            assert any(n["label"] == "Supplier" for n in graph_items[0]["payload"]["path"]["nodes"])
            cur.execute("SELECT status, error_code FROM task_nodes WHERE analysis_id=%s AND agent_role='evidence'", (res.analysis_id,))
            assert cur.fetchone() == ("COMPLETED", None)
    finally:
        conn.close()


def test_graph_scene_blocks_when_projection_not_ready_no_fake_success(graph_env):
    db = graph_env["db"]
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE graph_projections SET status='BUILDING' WHERE snapshot_id=%s", (SNAP,))
    finally:
        conn.close()
    res = AnalysisEngine(database=db).run(_request("ANL-M8-GRAPH-002"))
    assert res.status == "BLOCKED" and res.error_code == "GRAPH_NOT_READY"
    assert res.report_id is None or res.verdict is None
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            if res.report_id:
                cur.execute("SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='ANALYSIS_REPORT'", (res.analysis_id,))
                row = cur.fetchone()
                if row:
                    report = json.loads(row[0])
                    assert not any(c.startswith("graph:") for c in (report.get("citations") or []))
            cur.execute("SELECT COUNT(*) FROM evidence_refs WHERE analysis_id=%s AND source_type='GRAPH'", (res.analysis_id,))
            assert cur.fetchone()[0] == 0
    finally:
        conn.close()
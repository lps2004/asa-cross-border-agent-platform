# -*- coding: utf-8 -*-
"""M8 contract: UAT-31 MCP endpoints real graph.query, identity, schema drift, timeout, redaction."""
from __future__ import annotations

import json
import time
import uuid

import pytest
from neo4j import GraphDatabase

from app.domain.errors import AppError, ErrorCode
from app.graph.config import Neo4jConfig
from app.graph.projection import _delete_snapshot_graph, build_projection, ensure_indexes
from app.infrastructure.db import business_connect
from app.knowledge import KnowledgeService
from app.mcp import MCPServer
from app.query.nl2cypher import NL2CypherService
from app.tools.models import ToolContext
from tests.conftest import connect_root

SNAP = "SNP-000001"
TENANT, ENV, USER = "TNT-000001", "ENV-000001", "U-2001"
AS_OF = "2026-12-28T12:00:00+08:00"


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


def _ctx(**overrides) -> ToolContext:
    base = dict(
        role_code="A02", tenant_id=TENANT, env_id=ENV, user_id=USER,
        run_id="mcp-m8-test", trace_id="trc-mcp8-" + uuid.uuid4().hex[:8], as_of=AS_OF,
        scope_warehouses=("WH-US-01",),
    )
    base.update(overrides)
    return ToolContext(**base)


def _audit_rows(db: str, trace_id: str) -> list[dict]:
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT action, target, detail_json FROM audit_log WHERE trace_id=%s ORDER BY audit_id",
                (trace_id,),
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


class _SlowReader:
    def read(self, cypher: str, params: dict, timeout_s: float = 2.0):
        time.sleep(2.6)
        return {"rows": [], "truncated": False}

    def close(self) -> None:
        pass


def test_uat_31_knowledge_and_graph_endpoints_real_calls(graph_env):
    db = graph_env["db"]
    svc = KnowledgeService(database=db)
    svc.ingest_document(
        doc_id="DOC-MCP-M8", tenant_id=TENANT, env_id=ENV, title="店铺A补货政策",
        version=1, valid_from="2026-01-01T00:00:00+08:00", valid_until=None,
        scope={"shops": ["SHOP-US-01"]}, text="店铺 A 补货政策：安全库存补货计划预算上限 300000 分。",
    )
    server = MCPServer(database=db)
    ctx = _ctx(metadata={"scope_shops": ("SHOP-US-01",)})
    kres = server.call("knowledge.search", {"query": "补货政策", "top_k": 5}, ctx=ctx)
    assert kres.result["count"] >= 1 and kres.citations

    gres = server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径"}, ctx=ctx)
    assert gres.result["status"] == "EXECUTED" and gres.result["graph_ready"] is True
    assert gres.result["rows"] and gres.result["rows"][0]["citation"] == f"graph:{SNAP}:path:1"
    assert gres.result["plan"]["intent"] == "SKU_SUPPLIERS"
    assert gres.citations and all(c.startswith(f"graph:{SNAP}:path:") for c in gres.citations)
    rows = _audit_rows(db, ctx.trace_id)
    assert any(r["action"] == "tool_invoke" and r["target"] == "graph.query" for r in rows)


def test_uat_31_graph_not_ready_explicit_no_fabricated_rows(graph_env):
    db = graph_env["db"]
    server = MCPServer(database=db)
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE graph_projections SET status='BUILDING' WHERE snapshot_id=%s", (SNAP,))
    finally:
        conn.close()
    res = server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径"}, ctx=_ctx())
    assert res.result["status"] == "GRAPH_NOT_READY"
    assert res.result["error_code"] == "GRAPH_NOT_READY"
    assert res.result["graph_ready"] is False and res.result["rows"] == []
    assert res.citations == ()


def test_uat_31_identity_extra_args_and_redaction(graph_env):
    db, cfg = graph_env["db"], graph_env["cfg"]
    server = MCPServer(database=db)
    ctx = _ctx()
    with pytest.raises(AppError) as exc:
        server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径", "tenant_id": "TNT-000002"}, ctx=ctx)
    assert exc.value.code == ErrorCode.FORBIDDEN
    for key, value in {
        "url": "bolt://127.0.0.1:17687",
        "cypher": "MATCH (n) RETURN n",
        "endpoint": "http://evil/path",
        "database": "system",
        "credentials": "neo4j/password",
        "username": "neo4j",
        "password": "secret",
    }.items():
        with pytest.raises(AppError) as exc:
            server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径", key: value}, ctx=ctx)
        assert exc.value.code == ErrorCode.INVALID_ARGUMENT, key
    # missing identity is rejected
    with pytest.raises(AppError) as exc:
        server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径"}, ctx=_ctx(user_id=""))
    assert exc.value.code == ErrorCode.FORBIDDEN
    # audit detail must not leak credentials or bolt URI
    leaked = json.dumps(_audit_rows(db, ctx.trace_id), ensure_ascii=False)
    assert cfg.password not in leaked and cfg.write_password not in leaked
    assert cfg.uri not in leaked and "neo4j_admin_dev" not in leaked


def test_uat_31_schema_drift_rejected_until_reregister(graph_env):
    db = graph_env["db"]
    server = MCPServer(database=db)
    ctx = _ctx()
    endpoint = server.register_endpoint()
    hashes = {t["name"]: t["schema_hash"] for t in endpoint["tools_json"]["tools"]}
    assert set(hashes) == {"knowledge.search", "graph.query"} and all(len(h) == 64 for h in hashes.values())

    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tools_json FROM mcp_endpoints WHERE name=%s", (server.ENDPOINT_NAME,))
            payload = json.loads(cur.fetchone()[0])
            for tool in payload["tools"]:
                if tool["name"] == "graph.query":
                    tool["schema_hash"] = "0" * 64
            cur.execute(
                "UPDATE mcp_endpoints SET tools_json=%s WHERE name=%s",
                (json.dumps(payload, ensure_ascii=False), server.ENDPOINT_NAME),
            )
    finally:
        conn.close()
    with pytest.raises(AppError) as exc:
        server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径"}, ctx=ctx)
    assert exc.value.code == ErrorCode.MCP_SCHEMA_CHANGED
    assert any(r["action"] == "mcp_schema_changed" for r in _audit_rows(db, ctx.trace_id))
    # re-register refreshes the endpoint hash and calls work again
    server.register_endpoint()
    res = server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径"}, ctx=_ctx())
    assert res.result["status"] == "EXECUTED"


def test_uat_31_timeout_explicit_error_audited_no_secret_leak(graph_env):
    db = graph_env["db"]
    svc = NL2CypherService(database=db, reader=_SlowReader(), timeout_s=2.0)
    server = MCPServer(database=db, nl2cypher=svc)
    ctx = _ctx()
    with pytest.raises(AppError) as exc:
        server.call("graph.query", {"query": "查询 SKU-1001 到供应商的关系路径"}, ctx=ctx)
    assert exc.value.code == ErrorCode.TOOL_TIMEOUT
    assert "bolt://" not in exc.value.message and "password" not in exc.value.message.lower()
    rows = _audit_rows(db, ctx.trace_id)
    assert any(r["action"] in {"tool_timeout", "tool_error"} and r["target"] == "graph.query" for r in rows)
# -*- coding: utf-8 -*-
"""M6 integration: MCP handlers through ToolGateway (real knowledge.search, graph placeholder, isolation)."""
from __future__ import annotations

import uuid

import pytest

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.infrastructure.db import business_connect
from app.knowledge import KnowledgeService
from app.mcp import MCPServer
from app.tools.models import ToolContext

TENANT, ENV, USER = "TNT-000001", "ENV-000001", "U-2001"
AS_OF = "2026-12-28T12:00:00+08:00"


def _ctx(**overrides) -> ToolContext:
    base = dict(
        role_code="A02", tenant_id=TENANT, env_id=ENV, user_id=USER,
        run_id="mcp-test", trace_id="trc-mcp-" + uuid.uuid4().hex[:8], as_of=AS_OF,
    )
    base.update(overrides)
    return ToolContext(**base)


def _seed_knowledge(db: str) -> None:
    svc = KnowledgeService(database=db)
    svc.ingest_document(
        doc_id="DOC-MCP-A", tenant_id=TENANT, env_id=ENV, title="店铺A补货政策",
        version=1, valid_from="2026-01-01T00:00:00+08:00", valid_until=None,
        scope={"shops": ["SHOP-US-01"]}, text="店铺 A 补货政策：安全库存补货计划预算上限 300000 分。",
    )
    svc.ingest_document(
        doc_id="DOC-MCP-B", tenant_id=TENANT, env_id=ENV, title="店铺B补货政策",
        version=1, valid_from="2026-01-01T00:00:00+08:00", valid_until=None,
        scope={"shops": ["SHOP-US-02"]}, text="店铺 B 补货政策：仅限 B 店铺查看，预算 999999 分。",
    )


def test_mcp_knowledge_search_real_retrieval_scope_audit_and_cross_tenant_rejected(m2_db):
    _seed_knowledge(m2_db)
    server = MCPServer(database=m2_db)
    ctx = _ctx(scope_warehouses=("WH-US-01",), metadata={"scope_shops": ("SHOP-US-01",)})
    res = server.call("knowledge.search", {"query": "补货政策", "top_k": 10}, ctx=ctx)
    assert res.tool_name == "knowledge.search" and res.result["count"] >= 1
    docs = {h["doc_id"] for h in res.result["hits"]}
    assert "DOC-MCP-A" in docs and "DOC-MCP-B" not in docs
    assert res.citations and all(c in {h["citation"] for h in res.result["hits"]} for c in res.citations)
    assert res.audit_id

    # cross-tenant argument claims are rejected server-side
    with pytest.raises(AppError) as exc:
        server.call("knowledge.search", {"query": "补货政策", "tenant_id": "TNT-000002"}, ctx=ctx)
    assert exc.value.code == ErrorCode.FORBIDDEN
    # tenant 2 sees nothing from tenant 1
    t2 = server.call("knowledge.search", {"query": "补货政策"}, ctx=_ctx(tenant_id="TNT-000002"))
    assert t2.result["hits"] == [] and t2.result["count"] == 0
    # schema validation rejects extra args
    with pytest.raises(AppError) as exc:
        server.call("knowledge.search", {"query": "补货政策", "sql": "DROP TABLE x"}, ctx=ctx)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT


def test_mcp_graph_query_returns_graph_not_ready_and_budget_and_audit(m2_db):
    server = MCPServer(database=m2_db)
    ctx = _ctx()
    graph = server.call("graph.query", {"query": "WH-US-01 关联 SKU 路径"}, ctx=ctx)
    assert graph.result["status"] == "GRAPH_NOT_READY"
    assert graph.result["error_code"] == "GRAPH_NOT_READY"
    assert graph.result["graph_ready"] is False and graph.result["rows"] == []
    assert graph.citations == ()
    # budget reuse: zero tool budget rejects before execution
    tight = _ctx(budget=RunBudget(max_tool_calls=0, max_model_calls=1, timeout_s=10))
    with pytest.raises(AppError) as exc:
        server.call("graph.query", {"query": "x"}, ctx=tight)
    assert exc.value.code == ErrorCode.BUDGET_EXHAUSTED
    conn = business_connect("intel", m2_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT action, target, trace_id FROM audit_log WHERE trace_id=%s", (ctx.trace_id,))
            rows = list(cur.fetchall())
    finally:
        conn.close()
    assert any(r["action"] == "tool_invoke" and r["target"] == "graph.query" for r in rows)
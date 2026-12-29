# -*- coding: utf-8 -*-
"""M6 integration: full Agentic RAG (2 rounds, stop reasons, scoped cache)."""
from __future__ import annotations

from app.governance.cache import ScopedCache
from app.governance.scope import ScopeContext
from app.infrastructure.budget import RunBudget
from app.knowledge import KnowledgeService
from app.knowledge.agentic import AgenticRAG

TENANT, ENV = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


def _seed(svc: KnowledgeService):
    svc.ingest_document(
        doc_id="DOC-M6-RAG-1", tenant_id=TENANT, env_id=ENV, title="客诉处理",
        version=1, valid_from="2026-01-01T00:00:00+08:00", valid_until=None,
        scope={"roles": ["A03"]}, text="客诉处理流程：客户投诉需在 24 小时内登记工单并回访。",
    )
    svc.ingest_document(
        doc_id="DOC-M6-RAG-2", tenant_id=TENANT, env_id=ENV, title="补货预算",
        version=1, valid_from="2026-01-01T00:00:00+08:00", valid_until=None,
        scope={"roles": ["A03"]}, text="补货预算审批：安全库存补货计划上限 300000 分。",
    )


def test_agentic_rag_gap_rewrite_second_round_and_stop_reason(m2_db):
    svc = KnowledgeService(database=m2_db)
    _seed(svc)
    res = svc.agentic_retrieve(
        "差评处置", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
        role_code="A03", max_rounds=2,
    )
    assert res["rounds"] == 2 and res["sufficient"] is True
    assert res["stop_reason"] == "SUFFICIENT"
    assert res["rounds_detail"][0]["round"] == 1
    assert res["rounds_detail"][1]["strategy"] == "KEYWORD_EXPANSION"
    assert any(h["doc_id"] == "DOC-M6-RAG-1" for h in res["hits"])


def test_agentic_rag_no_new_evidence_and_max_rounds_stops(m2_db):
    svc = KnowledgeService(database=m2_db)
    _seed(svc)
    miss = svc.agentic_retrieve(
        "火星殖民许可证", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
        role_code="A03", max_rounds=2,
    )
    assert miss["rounds"] == 2 and miss["sufficient"] is False
    assert miss["stop_reason"] == "NO_NEW_EVIDENCE" and miss["gaps"] == ["NO_EVIDENCE"]
    one = svc.agentic_retrieve(
        "火星殖民许可证", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
        role_code="A03", max_rounds=1,
    )
    assert one["rounds"] == 1 and one["stop_reason"] == "MAX_ROUNDS"


def test_agentic_rag_subquestions_and_budget_exhaustion(m2_db):
    svc = KnowledgeService(database=m2_db)
    _seed(svc)
    both = svc.agentic_retrieve(
        "客诉处理流程", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A03",
        subquestions=["补货预算审批"], max_rounds=2,
    )
    assert both["rounds"] == 1 and both["sufficient"] is True
    docs = {h["doc_id"] for h in both["hits"]}
    assert {"DOC-M6-RAG-1", "DOC-M6-RAG-2"} <= docs

    budget = RunBudget(max_tool_calls=0, max_model_calls=1, timeout_s=30)
    cut = svc.agentic_retrieve(
        "火星殖民许可证", tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A03",
        max_rounds=2, budget=budget,
    )
    assert cut["rounds"] == 1 and cut["stop_reason"] == "BUDGET_EXHAUSTED"


def test_agentic_rag_cache_isolated_by_tenant_env_role_warehouse_and_as_of(m2_db):
    svc = KnowledgeService(database=m2_db)
    _seed(svc)
    cache = ScopedCache()
    rag = AgenticRAG(svc, cache=cache)
    scope = ScopeContext(
        tenant_id=TENANT, env_id=ENV, role_code="A03",
        allowed_warehouses=("WH-US-01",),
    )
    kwargs = dict(
        tenant_id=TENANT, env_id=ENV, as_of=AS_OF, role_code="A03",
        scope_warehouses=["WH-US-01"], top_k=5, max_rounds=2, scope=scope,
    )
    first = rag.retrieve("客诉处理流程", **kwargs)
    second = rag.retrieve("客诉处理流程", **kwargs)
    assert first["cache_hit"] is False and second["cache_hit"] is True
    # different as_of never reuses cache
    other_as_of = rag.retrieve("客诉处理流程", **dict(kwargs, as_of="2026-12-27T12:00:00+08:00"))
    assert other_as_of["cache_hit"] is False
    # role isolation
    other_role_scope = ScopeContext(tenant_id=TENANT, env_id=ENV, role_code="A04",
                                    allowed_warehouses=("WH-US-01",))
    other_role = rag.retrieve("客诉处理流程", **dict(kwargs, role_code="A04", scope=other_role_scope))
    assert other_role["cache_hit"] is False
    # warehouse dimension isolation and tenant isolation
    other_wh_scope = ScopeContext(tenant_id=TENANT, env_id=ENV, role_code="A03",
                                  allowed_warehouses=("WH-DE-01",))
    assert rag.retrieve("客诉处理流程", **dict(
        kwargs, scope_warehouses=["WH-DE-01"], scope=other_wh_scope,
    ))["cache_hit"] is False
    # cross-tenant scope cache namespace differs
    t2_scope = ScopeContext(tenant_id="TNT-000002", env_id=ENV, role_code="A03",
                            allowed_warehouses=("WH-US-01",))
    t2 = rag.retrieve("客诉处理流程", **dict(kwargs, tenant_id="TNT-000002", scope=t2_scope))
    assert t2["cache_hit"] is False and t2["hits"] == []
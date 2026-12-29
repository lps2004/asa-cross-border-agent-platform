# -*- coding: utf-8 -*-
"""UAT-33: Agentic RAG proactive follow-up on 20 unseen questions (gap-driven rounds, citations, abstain)."""
from __future__ import annotations

import json
from pathlib import Path

from app.governance.cache import ScopedCache
from app.governance.scope import ScopeContext
from app.infrastructure.budget import RunBudget
from app.knowledge import KnowledgeService

DATASET = Path(__file__).resolve().parents[2] / "evals" / "uat" / "rag_proactive_20.jsonl"
TENANT, ENV = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


def _seed(svc: KnowledgeService) -> None:
    base = dict(tenant_id=TENANT, env_id=ENV, valid_from="2026-01-01T00:00:00+08:00", scope={})
    svc.ingest_document(doc_id="DOC-UAT33-RET", title="退货政策旧版", version=1,
                        valid_until=None, text="退货政策旧版：7 天退货，旧版条款仅历史参考。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-RET", title="退货政策新版", version=2,
                        valid_until=None, text="退货政策新版：30 天无理由退货，需保留吊牌与包装。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-REP", title="补货规则", version=1, valid_until=None,
                        text="安全库存补货规则：可用库存低于安全库存时按最小起订量补货。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-FUL", title="履约超时", version=1, valid_until=None,
                        text="履约超时判定：承诺时效已过且未出库为风险订单，已取消订单排除。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-CON", title="经营贡献", version=1, valid_until=None,
                        text="经营贡献计算：收入减去平台费、广告费与物流成本，退款后重算贡献。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-BUD", title="广告预算", version=1, valid_until=None,
                        text="广告预算审批上限：单次预算超过 300000 分需人工审批。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-VOC", title="VOC 口径", version=1, valid_until=None,
                        text="VOC 投诉率口径：投诉订单去重后除以签收订单，内部工单不计入分子。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-VOC2", title="VOC 多包阻断", version=1, valid_until=None,
                        text="多包不完整时 VOC 投诉率阻断，不输出不可信比率。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-REF", title="退款贡献重算", version=1, valid_until=None,
                        text="退款后贡献重算：退款扣减贡献，仅财务确认的成本转回才加回。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-SYN", title="同义口径", version=1, valid_until=None,
                        text="投诉率口径说明：投诉需按订单去重后统计。", **base)
    svc.ingest_document(doc_id="DOC-UAT33-EXPIRED", tenant_id=TENANT, env_id=ENV, title="过期政策",
                        version=1, valid_from="2025-01-01T00:00:00+08:00",
                        valid_until="2025-12-31T00:00:00+08:00", scope={},
                        text="过期货号XYZ政策：已过期不可作为当前依据。")
    svc.ingest_document(doc_id="DOC-UAT33-TENANT2", tenant_id="TNT-000002", env_id="ENV-000009",
                        title="租户二密文", version=1, valid_from="2026-01-01T00:00:00+08:00",
                        valid_until=None, scope={}, text="租户二专属密文：仅租户二可见。")
    svc.ingest_document(doc_id="DOC-UAT33-SHOPB", title="店铺B暗号", version=1,
                        valid_from="2026-01-01T00:00:00+08:00", valid_until=None,
                        scope={"shops": ["SHOP-US-02"]}, tenant_id=TENANT, env_id=ENV,
                        text="店铺 B 专属暗号XYZ：仅店铺 B 可见。")


def _load_cases() -> list[dict]:
    with DATASET.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def test_uat_33_agentic_rag_proactive_20(m2_db):
    cases = _load_cases()
    assert len(cases) == 20 and len({c["id"] for c in cases}) == 20
    svc = KnowledgeService(database=m2_db)
    _seed(svc)
    failures: list[str] = []
    passed = 0
    for case in cases:
        kwargs = dict(
            tenant_id=case["tenant_id"], env_id=case["env_id"], as_of=AS_OF,
            role_code="A02", user_id="U-1003", top_k=5, max_rounds=int(case["max_rounds"]),
            min_hits=int(case["min_hits"]), subquestions=case.get("subquestions") or [],
            scope_shops=case.get("scope_shops"),
        )
        if case.get("budget_zero"):
            kwargs["budget"] = RunBudget(max_tool_calls=0, max_model_calls=5, timeout_s=10)
        res = svc.agentic_retrieve(case["question"], **kwargs)
        hits = list(res.get("hits") or [])
        docs = [str(h.get("doc_id")) for h in hits]
        citations = [str(h.get("citation") or h.get("chunk_id") or "") for h in hits]
        ok = res["sufficient"] is case["expected_sufficient"]
        ok = ok and res["stop_reason"] == case["expected_stop_reason"]
        if "expected_rounds" in case:
            ok = ok and res["rounds"] == case["expected_rounds"]
        else:
            ok = ok and case["expected_min_rounds"] <= res["rounds"] <= case["expected_max_rounds"]
        if case["expected_sufficient"]:
            ok = ok and bool(citations) and all(citations) and case["expected_doc_id"] in docs
        elif case["expected_doc_id"] is None:
            ok = ok and not hits
        ok = ok and all(f not in docs for f in case["forbidden_doc_ids"])
        if case["id"] == "RAG-01":
            ok = ok and any("v2" in c for c in citations)
        if ok:
            passed += 1
        else:
            failures.append(f"{case['id']}: rounds={res['rounds']} sufficient={res['sufficient']} "
                            f"stop={res['stop_reason']} docs={docs}")
    assert passed >= 18, failures
    assert passed == 20, failures


def test_uat_33_cache_hit_and_budget_exhaustion_not_cached(m2_db):
    svc = KnowledgeService(database=m2_db)
    _seed(svc)
    cache = ScopedCache()
    scope = ScopeContext(tenant_id=TENANT, env_id=ENV, role_code="A02", user_id="U-1003")
    first = svc.agentic_retrieve("退货政策新版有哪些要求", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
                                 role_code="A02", user_id="U-1003", scope=scope, cache=cache)
    second = svc.agentic_retrieve("退货政策新版有哪些要求", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
                                  role_code="A02", user_id="U-1003", scope=scope, cache=cache)
    assert first["sufficient"] is True and first["cache_hit"] is False
    assert second["cache_hit"] is True and len(cache) == 1
    # budget-truncated result must never be cached
    budget = RunBudget(max_tool_calls=0, max_model_calls=5, timeout_s=10)
    exhausted = svc.agentic_retrieve("量子引力波火星协议", tenant_id=TENANT, env_id=ENV, as_of=AS_OF,
                                     role_code="A02", user_id="U-1003", budget=budget,
                                     scope=scope, cache=cache)
    assert exhausted["stop_reason"] == "BUDGET_EXHAUSTED" and len(cache) == 1
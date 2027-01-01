# -*- coding: utf-8 -*-
"""M24 Task 4 integration: live PRODUCT_SELECTION detail artifact and decision cards."""
from __future__ import annotations

import json

import httpx

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from tests.integration._m24_fakes import (
    a02_query_plan_payload,
    domain_insight_payload,
    domain_role_from_system,
)

AS_OF = "2026-12-28T12:00:00+08:00"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _rows(db: str, sql: str, params=()):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _report(db: str, analysis_id: str):
    rows = _rows(
        db,
        "SELECT a.payload_json, t.budget_json, t.status FROM analysis_tasks t "
        "JOIN agent_artifacts a ON a.analysis_id=t.analysis_id AND a.kind='ANALYSIS_REPORT' "
        "WHERE t.analysis_id=%s ORDER BY a.plan_version DESC, a.artifact_id DESC LIMIT 1",
        (analysis_id,),
    )
    row = rows[0]
    budget = _json(row["budget_json"])
    return _json(row["payload_json"]), budget, row["status"]


def _detail(db: str, analysis_id: str):
    rows = _rows(
        db,
        "SELECT payload_json FROM agent_artifacts "
        "WHERE analysis_id=%s AND kind='ANALYSIS_DETAIL' ORDER BY artifact_id DESC LIMIT 1",
        (analysis_id,),
    )
    return _json(rows[0]["payload_json"]) if rows else None


def _request(**overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="请做 WH-US-01 的选品评估", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="PRODUCT_SELECTION",
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _gateway(a07_builder, captured=None):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        role = domain_role_from_system(system)
        if role:
            calls.append(f"{role.lower()}_domain_insight")
            content = domain_insight_payload(ctx, role)
        elif "A02" in system:
            calls.append("a02_query_plan")
            content = a02_query_plan_payload(ctx)
        elif "A07" in system:
            calls.append("a07_synthesis")
            if captured is not None:
                captured.append(ctx)
            content = a07_builder(ctx)
        elif "A08" in system:
            calls.append("a08_review")
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 80, "total_tokens": 180},
        })

    return ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    ), calls


def _selection_cards(ctx):
    refs = list(ctx.get("citations") or [])
    cards = []
    for c in ctx.get("rule_candidates") or []:
        card_refs = list(c.get("citations") or refs)[:1] or refs[:1]
        reason = (c.get("reasons") or ["规则评分给出该推荐档位"])[0][:200]
        gap = (c.get("data_gaps") or [])[:1]
        cards.append({
            "card_type": "selection_candidate",
            "offer_id": c["offer_id"],
            "matched_sku_id": c.get("matched_sku_id"),
            "recommendation": c["recommendation"],
            "why": [f"规则档位 {c['recommendation']}：{reason}"[:300]],
            "risks": [str(g)[:200] for g in gap],
            "next_steps": ["由业务人员人工复核后再决定是否推进。"],
            "evidence_refs": card_refs,
        })
    return cards


def _valid_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    refs = list(ctx.get("citations") or [])
    return {
        "headline": "选品评估解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "recommendations": [{
            "text": "请人工复核高优先级候选与数据缺口。",
            "evidence_refs": refs[:1],
        }],
        "decision_cards": _selection_cards(ctx),
        "caveats": ["仅基于演示市场快照，不自动改价/上架/补货/审批/执行。"],
    }


def test_live_selection_persists_detail_and_valid_decision_cards(m3_db):
    captured: list[dict] = []
    gateway, calls = _gateway(_valid_a07, captured)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())

    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == ["a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review"]
    assert len(captured) == 1
    ctx = captured[0]
    assert ctx["scene"] == "PRODUCT_SELECTION"
    assert ctx.get("domain_insights")
    assert ctx["rule_candidates"]
    first = ctx["rule_candidates"][0]
    for key in ("offer_id", "title", "category", "recommendation", "reasons", "citations"):
        assert key in first
    assert "evidence_items" not in ctx

    report, budget, status = _report(m3_db, res.analysis_id)
    assert status == "COMPLETED"
    interpretation = report.get("interpretation")
    assert isinstance(interpretation, dict)
    assert interpretation["scene"] == "PRODUCT_SELECTION"
    assert interpretation["model"]["purpose"] == "a07_synthesis"
    assert interpretation["model"]["mode"] == "live"
    cards = interpretation["decision_cards"]
    assert len(cards) == len(ctx["rule_candidates"])
    expected = {c["offer_id"]: c for c in ctx["rule_candidates"]}
    for card in cards:
        assert card["card_type"] == "selection_candidate"
        exp = expected[card["offer_id"]]
        assert card["matched_sku_id"] == exp["matched_sku_id"]
        assert card["recommendation"] == exp["recommendation"]
        assert card["why"]
        assert card["evidence_refs"]
        assert set(card["evidence_refs"]) <= set(ctx["citations"])

    detail = _detail(m3_db, res.analysis_id)
    assert detail is not None
    assert detail["scene"] == "PRODUCT_SELECTION"
    assert len(detail["candidates"]) == len(ctx["rule_candidates"])
    assert [c["offer_id"] for c in detail["candidates"]] == [c["offer_id"] for c in ctx["rule_candidates"]]
    for c in detail["candidates"]:
        assert c["title"] and c["category"]
        assert "reasons" in c and "data_gaps" in c and "citations" in c and "source_ref" in c
    # Rule findings are not replaced by model cards.
    assert [f["recommendation"] for f in report["findings"]] == [
        c["recommendation"] for c in ctx["rule_candidates"]
    ]
    assert budget["effective_mode"] == "live"
    assert budget["model_usage"]["live_calls"] == 4
    assert [c["purpose"] for c in budget["model_calls"]] == [
        "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]


def test_rule_mode_selection_keeps_old_report_without_interpretation(m3_db):
    gateway = ModelGateway(
        ModelConfig(mode="rule"),
        rule_handler=default_rule_handler,
        scripted_handler=default_rule_handler,
    )
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "COMPLETED", res.error_code
    report, budget, _ = _report(m3_db, res.analysis_id)
    assert "interpretation" not in report
    assert budget["effective_mode"] == "rule"
    detail = _detail(m3_db, res.analysis_id)
    assert detail is None
    assert sorted(a["kind"] for a in res.artifacts) == [
        "ANALYSIS_REPORT", "EVIDENCE_BUNDLE", "PROPOSAL_BRIEF", "REVIEW_VERDICT",
    ]


def test_live_selection_card_recommendation_mismatch_degrades_to_rule(m3_db):
    def a07(ctx):
        content = _valid_a07(ctx)
        cards = content["decision_cards"]
        assert cards
        original = cards[0]["recommendation"]
        cards[0]["recommendation"] = "AVOID" if original != "AVOID" else "PRIORITIZE"
        return content

    gateway, _ = _gateway(a07)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.degraded is True
    assert res.effective_mode == "rule"
    assert res.error_code == "MODEL_DECISION_MISMATCH"
    report, budget, _ = _report(m3_db, res.analysis_id)
    assert "interpretation" not in report
    assert report["summary"].startswith("WH-US-01")
    a07_call = next(c for c in budget["model_calls"] if c["purpose"] == "a07_synthesis")
    assert a07_call["degraded"] is True
    assert a07_call["degraded_reason"] == "MODEL_DECISION_MISMATCH"
    assert budget["effective_mode"] == "rule"


def test_live_selection_card_missing_candidate_degrades_to_rule(m3_db):
    def a07(ctx):
        content = _valid_a07(ctx)
        content["decision_cards"] = content["decision_cards"][:-1]
        return content

    gateway, _ = _gateway(a07)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.error_code == "MODEL_DECISION_MISMATCH"
    report, _, _ = _report(m3_db, res.analysis_id)
    assert "interpretation" not in report
    assert len(report["findings"]) >= 1

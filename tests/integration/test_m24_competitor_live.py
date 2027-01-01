# -*- coding: utf-8 -*-
"""M24 Task 4 integration: live COMPETITOR_DIFF detail artifact and decision cards."""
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
        question="请做 WH-US-01 的竞品差异与调整建议", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="COMPETITOR_DIFF",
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
            "usage": {"prompt_tokens": 120, "completion_tokens": 100, "total_tokens": 220},
        })

    return ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    ), calls


def _competitor_cards(ctx):
    refs = list(ctx.get("citations") or [])
    cards = []
    for row in ctx.get("rule_rows") or []:
        row_refs = list(row.get("citations") or refs)[:1] or refs[:1]
        adjustments = []
        for s in row.get("suggestions") or []:
            detail = str(s.get("detail") or "该建议需要人工确认后由业务决定是否采纳。")
            if s.get("code") == "CONFIRM_MATCH":
                detail = "低置信度匹配待人工确认，仅供参考，不计入已确认竞品差异。"
            adjustments.append({
                "suggestion_code": s["code"],
                "priority": s["priority"],
                "title": str(s.get("title") or "调整建议")[:200],
                "detail": detail[:400],
                "requires_manual_confirmation": True,
                "evidence_refs": list(s.get("evidence_refs") or row_refs)[:1] or refs[:1],
            })
        review_cmp = row.get("review_comparison") or {}
        review_text = (
            "我方缺少同口径口碑评分与评论数据，仅参考竞品基线，不判断我方口碑优劣。"
            if review_cmp.get("own_rating_available") is False
            else "按规则评论基线解释口碑差异。"
        )
        cards.append({
            "card_type": "competitor_sku",
            "sku_id": row["sku_id"],
            "positioning": row["positioning"],
            "headline": f"{row['sku_id']} 竞品差异与调整建议",
            "price_diff": "规则显示当前价格定位，具体价差与价格带见规则明细。",
            "review_diff": review_text,
            "selling_point_diff": "按规则结果解释共同卖点、我方独有卖点与竞品侧重卖点。",
            "adjustments": adjustments,
            "evidence_refs": row_refs,
        })
    return cards


def _valid_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    refs = list(ctx.get("citations") or [])
    return {
        "headline": "竞品差异解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "recommendations": [{
            "text": "所有调整建议均需人工确认后再由业务决定是否采纳。",
            "evidence_refs": refs[:1],
        }],
        "decision_cards": _competitor_cards(ctx),
        "caveats": ["演示合成快照，非真实抓取；不自动改价/上架/补货/审批/执行。"],
    }


def test_live_competitor_persists_detail_and_valid_decision_cards(m3_db):
    captured: list[dict] = []
    gateway, calls = _gateway(_valid_a07, captured)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())

    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == ["a03_domain_insight", "a07_synthesis", "a08_review"]
    assert len(captured) == 1
    ctx = captured[0]
    assert ctx["scene"] == "COMPETITOR_DIFF"
    assert ctx.get("domain_insights")
    assert ctx["rule_rows"]
    first = ctx["rule_rows"][0]
    for key in ("sku_id", "positioning", "price_comparison", "review_comparison", "selling_point_comparison", "suggestions"):
        assert key in first
    assert "evidence_items" not in ctx

    report, budget, status = _report(m3_db, res.analysis_id)
    assert status == "COMPLETED"
    interpretation = report.get("interpretation")
    assert isinstance(interpretation, dict)
    assert interpretation["scene"] == "COMPETITOR_DIFF"
    cards = interpretation["decision_cards"]
    assert len(cards) == len(ctx["rule_rows"])
    expected = {r["sku_id"]: r for r in ctx["rule_rows"]}
    for card in cards:
        assert card["card_type"] == "competitor_sku"
        row = expected[card["sku_id"]]
        assert card["positioning"] == row["positioning"]
        exp_suggestions = {s["code"]: s for s in row["suggestions"]}
        assert len(card["adjustments"]) == len(exp_suggestions)
        assert {a["suggestion_code"] for a in card["adjustments"]} == set(exp_suggestions)
        for adj in card["adjustments"]:
            exp_s = exp_suggestions[adj["suggestion_code"]]
            assert adj["priority"] == exp_s["priority"]
            assert adj["requires_manual_confirmation"] is True
            assert adj["evidence_refs"]
        assert card["price_diff"] and card["review_diff"] and card["selling_point_diff"]
        assert card["evidence_refs"]

    detail = _detail(m3_db, res.analysis_id)
    assert detail is not None
    assert detail["scene"] == "COMPETITOR_DIFF"
    assert len(detail["rows"]) == len(ctx["rule_rows"])
    for row in detail["rows"]:
        assert row["suggestions"]
        for s in row["suggestions"]:
            assert s["detail"] and s["evidence_refs"]
            assert s["requires_manual_confirmation"] is True
        assert "price_comparison" in row and "review_comparison" in row
        assert "selling_point_comparison" in row
    assert "manual_confirmation_queue" in detail and "unmatched_offers" in detail

    # Rule findings stay deterministic and unchanged.
    exp_pos = {r["sku_id"]: r["positioning"] for r in ctx["rule_rows"]}
    assert {f["sku_id"]: f["positioning"] for f in report["findings"]} == exp_pos
    assert budget["effective_mode"] == "live"
    assert budget["model_usage"]["live_calls"] == 3


def test_live_competitor_changed_suggestion_code_degrades_to_rule(m3_db):
    def a07(ctx):
        content = _valid_a07(ctx)
        cards = content["decision_cards"]
        assert cards and cards[0]["adjustments"]
        original = cards[0]["adjustments"][0]["suggestion_code"]
        cards[0]["adjustments"][0]["suggestion_code"] = (
            "PRICE_REVIEW" if original != "PRICE_REVIEW" else "PRICE_ADVANTAGE"
        )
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
    assert a07_call["degraded"] is True and a07_call["degraded_reason"] == "MODEL_DECISION_MISMATCH"
    assert budget["effective_mode"] == "rule"


def test_live_competitor_missing_manual_confirmation_degrades_to_rule(m3_db):
    def a07(ctx):
        content = _valid_a07(ctx)
        cards = content["decision_cards"]
        assert cards and cards[0]["adjustments"]
        del cards[0]["adjustments"][0]["requires_manual_confirmation"]
        return content

    gateway, _ = _gateway(a07)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    # M24 严格决策卡 Schema 在网关层就拒绝缺字段，早于输出 guard，因此原因为 MODEL_OUTPUT_INVALID。
    assert res.error_code == "MODEL_OUTPUT_INVALID"
    report, _, _ = _report(m3_db, res.analysis_id)
    assert "interpretation" not in report


def test_rule_mode_competitor_keeps_old_report_without_interpretation(m3_db):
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

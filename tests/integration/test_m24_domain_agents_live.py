# -*- coding: utf-8 -*-
"""M24 Task 9 integration: A03-A06 live domain agents, guards and degradation."""
from __future__ import annotations

import hashlib
import json

import httpx
import pytest
import pymysql

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from scripts._env import mysql_root_config, schema_topology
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


def _request(scene: str, question: str) -> AnalysisRequest:
    return AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question=question, warehouse_id="WH-US-01", as_of=AS_OF, scene=scene,
    )


def _selection_a07(ctx):
    refs = list(ctx.get("citations") or [])
    cards = []
    for c in ctx.get("rule_candidates") or []:
        card_refs = list(c.get("citations") or refs)[:1] or refs[:1]
        reason = (c.get("reasons") or ["规则评分给出该推荐档位"])[0][:200]
        cards.append({
            "card_type": "selection_candidate",
            "offer_id": c["offer_id"],
            "matched_sku_id": c.get("matched_sku_id"),
            "recommendation": c["recommendation"],
            "why": [f"规则档位 {c['recommendation']}：{reason}"[:300]],
            "risks": [str(g)[:200] for g in (c.get("data_gaps") or [])[:1]],
            "next_steps": ["由业务人员人工复核后再决定是否推进。"],
            "evidence_refs": card_refs,
        })
    base = str(ctx.get("base_summary") or "")[:1200]
    return {
        "headline": "选品评估解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "recommendations": [{
            "text": "请人工复核高优先级候选与数据缺口。", "evidence_refs": refs[:1],
        }],
        "decision_cards": cards,
        "caveats": ["仅基于演示市场快照。"],
    }


def _competitor_a07(ctx):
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
    base = str(ctx.get("base_summary") or "")[:1200]
    return {
        "headline": "竞品差异解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "recommendations": [{
            "text": "所有调整建议均需人工确认后再由业务决定是否采纳。",
            "evidence_refs": refs[:1],
        }],
        "decision_cards": cards,
        "caveats": ["演示合成快照，非真实抓取。"],
    }


def _generic_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    refs = list(ctx.get("citations") or [])
    return {
        "headline": "专域分析解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "recommendations": [{
            "text": "请由业务人员复核规则结论与数据缺口。", "evidence_refs": refs[:1],
        }],
        "decision_cards": [],
        "caveats": ["仅基于当前快照，不自动执行任何写操作。"],
    }


def _gateway(*, domain_override=None):
    calls: list[str] = []
    contexts: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        role = domain_role_from_system(system)
        if role:
            name = f"{role.lower()}_domain_insight"
            calls.append(name)
            contexts.append((name, ctx))
            if domain_override is not None:
                content = domain_override(role, ctx, request)
            else:
                content = domain_insight_payload(ctx, role)
        elif "A02" in system:
            name = "a02_query_plan"
            calls.append(name)
            contexts.append((name, ctx))
            content = a02_query_plan_payload(ctx)
        elif "A07" in system:
            name = "a07_synthesis"
            calls.append(name)
            contexts.append((name, ctx))
            scene = ctx.get("scene")
            if scene == "PRODUCT_SELECTION":
                content = _selection_a07(ctx)
            elif scene == "COMPETITOR_DIFF":
                content = _competitor_a07(ctx)
            else:
                content = _generic_a07(ctx)
        elif "A08" in system:
            name = "a08_review"
            calls.append(name)
            contexts.append((name, ctx))
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 70, "completion_tokens": 50, "total_tokens": 120},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    return gateway, calls, contexts


def _rule_gateway():
    return ModelGateway(
        ModelConfig(mode="rule"),
        rule_handler=default_rule_handler,
        scripted_handler=default_rule_handler,
    )


def _report(db: str, analysis_id: str) -> dict:
    rows = _rows(
        db,
        "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='ANALYSIS_REPORT' "
        "ORDER BY plan_version DESC, artifact_id DESC LIMIT 1",
        (analysis_id,),
    )
    return _json(rows[0]["payload_json"])


def _proposal(db: str, analysis_id: str) -> dict:
    rows = _rows(
        db,
        "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='PROPOSAL_BRIEF' "
        "ORDER BY artifact_id DESC LIMIT 1",
        (analysis_id,),
    )
    return _json(rows[0]["payload_json"])


def _insights(db: str, analysis_id: str) -> list[dict]:
    rows = _rows(
        db,
        "SELECT artifact_id, producer_role, payload_json FROM agent_artifacts "
        "WHERE analysis_id=%s AND kind='AGENT_INSIGHT' ORDER BY artifact_id",
        (analysis_id,),
    )
    return [{**r, "payload_json": _json(r["payload_json"])} for r in rows]


def _budget(db: str, analysis_id: str) -> dict:
    rows = _rows(db, "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,))
    return _json(rows[0]["budget_json"])


SCENARIOS = [
    (
        "PRODUCT_SELECTION", "请做 WH-US-01 的选品评估",
        "A03", "replenishment", "product_selection", "a03_domain_insight",
        ["a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review"], True,
    ),
    (
        "COMPETITOR_DIFF", "请做 WH-US-01 的竞品差异与调整建议",
        "A03", "replenishment", "competitor_diff", "a03_domain_insight",
        ["a03_domain_insight", "a07_synthesis", "a08_review"], True,
    ),
    (
        "REPLENISHMENT_PLAN", "请做 WH-US-01 的补货规划",
        "A03", "replenishment", "supply", "a03_domain_insight",
        ["a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review"], False,
    ),
    (
        "FULFILLMENT", "请做 WH-US-01 的履约风险分析",
        "A04", "fulfillment", "fulfillment", "a04_domain_insight",
        ["a02_query_plan", "a04_domain_insight", "a07_synthesis", "a08_review"], False,
    ),
    (
        "VOC", "请做 WH-US-01 的 VOC 分析",
        "A05", "voc", "voc", "a05_domain_insight",
        ["a02_query_plan", "a05_domain_insight", "a07_synthesis", "a08_review"], False,
    ),
    (
        "CONTRIBUTION", "请做 WH-US-01 的经营贡献分析",
        "A06", "contribution", "contribution", "a06_domain_insight",
        ["a02_query_plan", "a06_domain_insight", "a07_synthesis", "a08_review"], False,
    ),
]


@pytest.mark.parametrize(
    "scene,question,role_code,role_name,domain,purpose,expected_purposes,has_detail",
    SCENARIOS,
    ids=[row[0] for row in SCENARIOS],
)
def test_live_domain_scene_emits_role_insight_and_preserves_rule_output(
    m3_db, scene, question, role_code, role_name, domain, purpose, expected_purposes, has_detail,
):
    req = _request(scene, question)
    rule_res = AnalysisEngine(database=m3_db, model_gateway=_rule_gateway()).run(req)
    assert rule_res.status == "COMPLETED", rule_res.error_code
    rule_report = _report(m3_db, rule_res.analysis_id)
    rule_proposal = _proposal(m3_db, rule_res.analysis_id)
    assert "interpretation" not in rule_report

    gateway, calls, contexts = _gateway()
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(req)
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == expected_purposes
    assert [c["purpose"] for c in _budget(m3_db, res.analysis_id)["model_calls"]] == expected_purposes
    budget = _budget(m3_db, res.analysis_id)
    for call in budget["model_calls"]:
        assert call["mode"] == "live" and call["degraded"] is False
    assert all(c["mode"] == "live" for c in budget["model_calls"])

    insights = _insights(m3_db, res.analysis_id)
    assert len(insights) == 1
    insight = insights[0]
    assert insight["producer_role"] == role_name
    payload = insight["payload_json"]
    assert payload["schema_version"] == 1
    assert payload["role_code"] == role_code
    assert payload["scene"] == scene
    assert payload["domain"] == domain
    assert payload["degraded"] is False and payload["degraded_reason"] is None
    assert payload["model"] == {
        "purpose": purpose, "mode": "live", "model": "nvidia/test-model",
    }
    assert payload["headline"]
    assert payload["key_points"] and payload["evidence_refs"]

    domain_msgs = _rows(
        m3_db,
        "SELECT from_role, to_role, payload_json FROM agent_messages "
        "WHERE analysis_id=%s AND message_type='domain_result'",
        (res.analysis_id,),
    )
    assert len(domain_msgs) == 1
    assert domain_msgs[0]["from_role"] == role_name
    assert domain_msgs[0]["to_role"] == "synthesis"
    dm = _json(domain_msgs[0]["payload_json"])
    assert dm["role_code"] == role_code and dm["domain"] == domain
    assert dm["insight_artifact_id"] == insight["artifact_id"]
    assert dm["degraded"] is False

    insight_ctx = next(ctx for name, ctx in contexts if name == purpose)
    assert insight_ctx["role_code"] == role_code
    assert insight_ctx["domain"] == domain
    assert insight_ctx["scene"] == scene
    assert insight_ctx["base_summary"]
    if has_detail:
        assert isinstance(insight_ctx.get("analysis_detail"), dict) and insight_ctx["analysis_detail"]
    else:
        assert insight_ctx.get("analysis_detail") is None

    a07_ctx = next(ctx for name, ctx in contexts if name == "a07_synthesis")
    domain_insights = a07_ctx.get("domain_insights") or []
    assert len(domain_insights) == 1
    assert domain_insights[0]["role_code"] == role_code
    assert domain_insights[0]["domain"] == domain
    assert domain_insights[0]["headline"] == payload["headline"]
    assert domain_insights[0]["degraded"] is False

    live_report = _report(m3_db, res.analysis_id)
    live_proposal = _proposal(m3_db, res.analysis_id)
    assert live_report["findings"] == rule_report["findings"]
    for key in ("action", "domain", "params"):
        assert live_proposal.get(key) == rule_proposal.get(key)
    interp = live_report.get("interpretation")
    assert isinstance(interp, dict)
    assert interp["scene"] == scene
    assert interp["model"]["purpose"] == "a07_synthesis"
    assert interp["model"]["mode"] == "live"


def test_domain_insight_timeout_degrades_only_that_domain(m3_db):
    def fail_a05(role, ctx, request):
        if role == "A05":
            raise httpx.ReadTimeout("upstream timeout", request=request)
        return domain_insight_payload(ctx, role)

    gateway, calls, contexts = _gateway(domain_override=fail_a05)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(
        _request("VOC", "请做 WH-US-01 的 VOC 分析")
    )
    assert res.status == "DEGRADED"
    assert res.effective_mode == "rule"
    assert res.error_code == "MODEL_TIMEOUT"
    assert calls == ["a02_query_plan", "a05_domain_insight", "a07_synthesis", "a08_review"]
    insights = _insights(m3_db, res.analysis_id)
    assert len(insights) == 1
    payload = insights[0]["payload_json"]
    assert payload["role_code"] == "A05" and payload["domain"] == "voc"
    assert payload["degraded"] is True
    assert payload["degraded_reason"] == "MODEL_TIMEOUT"
    assert payload["model"]["mode"] == "rule_fallback"
    assert payload["model"]["purpose"] == "a05_domain_insight"
    budget = _budget(m3_db, res.analysis_id)
    a05_call = next(c for c in budget["model_calls"] if c["purpose"] == "a05_domain_insight")
    assert a05_call["degraded"] is True and a05_call["degraded_reason"] == "MODEL_TIMEOUT"
    assert all(
        c["mode"] == "live" and not c["degraded"]
        for c in budget["model_calls"] if c["purpose"] != "a05_domain_insight"
    )
    a07_ctx = next(ctx for name, ctx in contexts if name == "a07_synthesis")
    di = a07_ctx["domain_insights"][0]
    assert di["role_code"] == "A05" and di["degraded"] is True
    report = _report(m3_db, res.analysis_id)
    assert isinstance(report.get("interpretation"), dict)
    assert report["summary"]
    assert report["facts"]


def test_domain_insight_hallucinated_number_falls_back_without_touching_rule_results(m3_db):
    def hallucinate_a03(role, ctx, request):
        if role == "A03":
            return {
                "headline": "选品洞察（只读）",
                "key_points": [{
                    "text": "预计可额外带来 999999 分利润。",
                    "evidence_refs": list(ctx.get("citations") or [])[:1],
                }],
                "risks": [],
                "recommendations": [],
                "evidence_refs": list(ctx.get("citations") or [])[:1],
            }
        return domain_insight_payload(ctx, role)

    rule_res = AnalysisEngine(database=m3_db, model_gateway=_rule_gateway()).run(
        _request("PRODUCT_SELECTION", "请做 WH-US-01 的选品评估")
    )
    rule_report = _report(m3_db, rule_res.analysis_id)
    rule_proposal = _proposal(m3_db, rule_res.analysis_id)

    gateway, calls, _ = _gateway(domain_override=hallucinate_a03)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(
        _request("PRODUCT_SELECTION", "请做 WH-US-01 的选品评估")
    )
    assert res.status == "DEGRADED"
    assert res.error_code == "INTERPRETATION_UNGROUNDED"
    assert calls == ["a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review"]
    insights = _insights(m3_db, res.analysis_id)
    assert len(insights) == 1
    payload = insights[0]["payload_json"]
    assert payload["role_code"] == "A03"
    assert payload["degraded"] is True
    assert payload["degraded_reason"] == "INTERPRETATION_UNGROUNDED"
    assert payload["model"]["mode"] == "rule_fallback"
    assert "999999" not in json.dumps(payload, ensure_ascii=False)
    budget = _budget(m3_db, res.analysis_id)
    a03_call = next(c for c in budget["model_calls"] if c["purpose"] == "a03_domain_insight")
    assert a03_call["degraded"] is True
    assert a03_call["degraded_reason"] == "INTERPRETATION_UNGROUNDED"
    live_report = _report(m3_db, res.analysis_id)
    live_proposal = _proposal(m3_db, res.analysis_id)
    assert live_report["findings"] == rule_report["findings"]
    assert live_proposal["params"] == rule_proposal["params"]
    assert "999999" not in json.dumps(live_report, ensure_ascii=False)


def _business_digest() -> str:
    cfg = mysql_root_config()
    topo = schema_topology()
    conn = pymysql.connect(**cfg, autocommit=True)
    counts: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            for key in ("supply", "trade"):
                db = topo[key]["test_name"]
                cur.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name",
                    (db,),
                )
                for (table_name,) in cur.fetchall():
                    cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table_name}`")
                    counts[f"{key}.{table_name}"] = int(cur.fetchone()[0])
    finally:
        conn.close()
    return hashlib.sha256(
        json.dumps(counts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def test_live_domain_scene_has_no_business_table_writes(m3_db):
    before = _business_digest()
    gateway, _, _ = _gateway()
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(
        _request("PRODUCT_SELECTION", "请做 WH-US-01 的选品评估")
    )
    assert res.status == "COMPLETED", res.error_code
    assert _business_digest() == before

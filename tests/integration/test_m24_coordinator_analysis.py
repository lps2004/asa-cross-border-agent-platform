# -*- coding: utf-8 -*-
"""M24 Task 2 integration: live A01 routing, task brief messages and rule routing baseline."""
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
QUESTION = "请帮我看看最近哪个方向更值得投入"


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


def _request(**overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question=QUESTION, warehouse_id="WH-US-01", as_of=AS_OF,
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _coordinator_content():
    return {
        "scene": "PRODUCT_SELECTION",
        "confidence": 0.93,
        "rationale": "用户在问业务方向投入，应走选品评估。",
        "focus": "评估近期值得投入的选品方向",
        "subquestions": ["候选评分与毛利如何？", "有哪些数据缺口？"],
        "assignments": [
            {"agent_role": "evidence", "task": "收集选品只读证据"},
            {"agent_role": "replenishment", "task": "整理选品候选与风险"},
            {"agent_role": "synthesis", "task": "输出选品结论"},
            {"agent_role": "review", "task": "复核证据与只读边界"},
        ],
    }


def _live_gateway(calls: list[str]):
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
        elif "A01" in system:
            calls.append("a01_coordination")
            content = _coordinator_content()
        elif "A07" in system:
            calls.append("a07_synthesis")
            if ctx.get("response_format") == "interpretation_v1":
                base = str(ctx.get("base_summary") or "")[:1200]
                citations = list(ctx.get("citations") or [])
                if ctx.get("scene") == "PRODUCT_SELECTION":
                    cards = [{
                        "card_type": "selection_candidate",
                        "offer_id": c["offer_id"],
                        "matched_sku_id": c.get("matched_sku_id"),
                        "recommendation": c["recommendation"],
                        "why": ["规则评分与档位已给出，需结合毛利与数据缺口人工复核。"],
                        "risks": [],
                        "next_steps": ["人工确认后再做业务决策。"],
                        "evidence_refs": citations[:1],
                    } for c in (ctx.get("rule_candidates") or [])]
                    content = {
                        "headline": "选品评估解读（只读）",
                        "summary": base,
                        "key_points": (
                            [{"text": base[:300], "evidence_refs": citations[:1]}] if citations else []
                        ),
                        "decision_cards": cards,
                        "caveats": ["仅基于当前演示市场快照。"],
                    }
                else:
                    content = {
                        "headline": "补货分析解读（只读）",
                        "summary": base,
                        "key_points": (
                            [{"text": base[:300], "evidence_refs": citations[:1]}] if citations else []
                        ),
                        "decision_cards": [],
                        "caveats": ["仅基于当前快照。"],
                    }
            else:
                content = {"summary": ctx["base_summary"]}
        elif "A08" in system:
            calls.append("a08_review")
            content = {"verdict": "PASS", "issues": []}
        else:
            raise AssertionError(system)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
        })

    return ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )


def test_live_question_routes_by_a01_and_writes_task_brief_messages(m3_db):
    calls: list[str] = []
    engine = AnalysisEngine(database=m3_db, model_gateway=_live_gateway(calls))
    res = engine.run(_request())

    assert res.status == "COMPLETED", res.error_code
    assert res.mode == "live" and res.effective_mode == "live"
    assert calls == [
        "a01_coordination", "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]
    node_rows = _rows(m3_db, "SELECT agent_role, scene, status FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,))
    by_role = {r["agent_role"]: r for r in node_rows}
    assert all(r["scene"] == "PRODUCT_SELECTION" for r in node_rows)
    assert by_role["coordinator"]["status"] == "COMPLETED"
    assert by_role["replenishment"]["status"] == "COMPLETED"
    assert by_role["fulfillment"]["status"] == "SKIPPED"

    task = _rows(m3_db, "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    budget = _json(task["budget_json"])
    assert budget["route_source"] == "llm"
    assert budget["route"]["scene"] == "PRODUCT_SELECTION"
    assert budget["route"]["confidence"] == 0.93
    assert budget["requested_mode"] == "live" and budget["effective_mode"] == "live"
    assert budget["model_usage"]["live_calls"] == 5
    assert budget["model_usage"]["degraded_calls"] == 0
    purposes = [c["purpose"] for c in budget["model_calls"]]
    assert purposes == [
        "a01_coordination", "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]
    a01_call = budget["model_calls"][0]
    assert a01_call["role_code"] == "A01" and a01_call["mode"] == "live"
    assert a01_call["prompt_version"]
    assert "test-key" not in json.dumps(budget, ensure_ascii=False)

    messages = _rows(
        m3_db,
        "SELECT to_role, payload_json FROM agent_messages "
        "WHERE analysis_id=%s AND message_type='task_assignment' ORDER BY seq",
        (res.analysis_id,),
    )
    by_target = {m["to_role"]: _json(m["payload_json"]) for m in messages}
    assert {"evidence", "replenishment", "synthesis", "review"} <= set(by_target)
    ev = by_target["evidence"]
    assert ev["route_source"] == "llm"
    assert ev["focus"] == "评估近期值得投入的选品方向"
    assert ev["subquestions"] == ["候选评分与毛利如何？", "有哪些数据缺口？"]
    assert ev["role_task"] == "收集选品只读证据"
    assert by_target["replenishment"]["role_task"] == "整理选品候选与风险"
    assert "task" not in ev or ev["task"] != "整理选品候选与风险"


def test_explicit_scene_skips_a01_model_even_in_live_mode(m3_db):
    calls: list[str] = []
    engine = AnalysisEngine(database=m3_db, model_gateway=_live_gateway(calls))
    res = engine.run(_request(scene="REPLENISHMENT"))

    assert res.status == "COMPLETED", res.error_code
    assert "a01_coordination" not in calls
    assert calls == ["a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review"]
    task = _rows(m3_db, "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    budget = _json(task["budget_json"])
    assert budget["route_source"] == "explicit"
    assert budget["route"]["scene"] == "REPLENISHMENT"
    assert [c["purpose"] for c in budget["model_calls"]] == [
        "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]
    fresh = [m for m in _rows(
        m3_db,
        "SELECT payload_json FROM agent_messages WHERE analysis_id=%s AND message_type='task_assignment' AND to_role='evidence'",
        (res.analysis_id,),
    )]
    assert _json(fresh[0]["payload_json"])["route_source"] == "explicit"


def test_rule_mode_still_uses_keyword_route_without_a01_model_call(m3_db):
    purposes: list[str] = []

    def rule(purpose, messages):
        purposes.append(purpose)
        return default_rule_handler(purpose, messages)

    gateway = ModelGateway(ModelConfig(mode="rule"), rule_handler=rule, scripted_handler=rule)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request(
        question="请做 WH-US-01 的选品评估",
    ))
    assert res.status == "COMPLETED"
    assert "a01_coordination" not in purposes
    assert purposes == ["a07_synthesis", "a08_review"]
    task = _rows(m3_db, "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    budget = _json(task["budget_json"])
    assert budget["route_source"] == "rule"
    assert budget["route"]["scene"] == "PRODUCT_SELECTION"
    assert budget["effective_mode"] == "rule"
    assert budget["model_usage"]["live_calls"] == 0
    messages = _rows(
        m3_db,
        "SELECT payload_json FROM agent_messages WHERE analysis_id=%s AND message_type='task_assignment' AND to_role='evidence'",
        (res.analysis_id,),
    )
    payload = _json(messages[0]["payload_json"])
    assert "route_source" not in payload
    assert "role_task" not in payload

# -*- coding: utf-8 -*-
"""M24 Task 9 integration: JOINT parallel A03-A06 live domain agents and isolation."""
from __future__ import annotations

import json
import threading
import time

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


def _request() -> AnalysisRequest:
    return AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="请做 WH-US-01 的联合经营分析", warehouse_id="WH-US-01",
        as_of=AS_OF, scene="JOINT",
    )


def _generic_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    refs = list(ctx.get("citations") or [])
    return {
        "headline": "联合经营分析解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
        "recommendations": [{
            "text": "请由业务人员分域复核规则结论与数据缺口。", "evidence_refs": refs[:1],
        }],
        "decision_cards": [],
        "caveats": ["仅基于当前快照，不自动执行任何写操作。"],
    }


def _gateway(*, slow_domains: bool = False, fail_role: str | None = None):
    calls: list[str] = []
    contexts: list[tuple[str, dict]] = []
    lock = threading.Lock()
    active = {"now": 0, "max": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        system = body["messages"][0]["content"]
        ctx = json.loads(body["messages"][-1]["content"])
        role = domain_role_from_system(system)
        if role:
            name = f"{role.lower()}_domain_insight"
            with lock:
                calls.append(name)
                contexts.append((name, ctx))
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            try:
                if slow_domains:
                    time.sleep(0.15)
                if fail_role == role:
                    raise httpx.ReadTimeout("upstream timeout", request=request)
                content = domain_insight_payload(ctx, role)
            finally:
                with lock:
                    active["now"] -= 1
        elif "A02" in system:
            name = "a02_query_plan"
            with lock:
                calls.append(name)
                contexts.append((name, ctx))
            content = a02_query_plan_payload(ctx)
        elif "A07" in system:
            name = "a07_synthesis"
            with lock:
                calls.append(name)
                contexts.append((name, ctx))
            content = _generic_a07(ctx)
        elif "A08" in system:
            name = "a08_review"
            with lock:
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
    return gateway, calls, contexts, active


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
        "AND producer_role='synthesis' ORDER BY artifact_id DESC LIMIT 1",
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


def test_joint_live_parallel_domain_agents_emit_insights_and_feed_a07(m3_db):
    req = _request()
    rule_res = AnalysisEngine(database=m3_db, model_gateway=_rule_gateway()).run(req)
    assert rule_res.status == "COMPLETED", rule_res.error_code
    rule_report = _report(m3_db, rule_res.analysis_id)
    rule_proposal = _proposal(m3_db, rule_res.analysis_id)
    assert "interpretation" not in rule_report

    gateway, calls, contexts, active = _gateway()
    engine = AnalysisEngine(database=m3_db, model_gateway=gateway)
    task_lock = threading.Lock()
    task_active = {"now": 0, "max": 0}

    def _wrap(fn):
        def inner(*args, **kwargs):
            with task_lock:
                task_active["now"] += 1
                task_active["max"] = max(task_active["max"], task_active["now"])
            try:
                time.sleep(0.1)
                return fn(*args, **kwargs)
            finally:
                with task_lock:
                    task_active["now"] -= 1
        return inner

    engine._run_replenishment = _wrap(engine._run_replenishment)
    engine._run_domain = _wrap(engine._run_domain)
    res = engine.run(req)
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False

    domain_purposes = {
        "a03_domain_insight", "a04_domain_insight", "a05_domain_insight", "a06_domain_insight",
    }
    assert calls[0] == "a02_query_plan"
    assert calls[-2:] == ["a07_synthesis", "a08_review"]
    assert len(calls) == 7
    assert set(calls[1:5]) == domain_purposes
    assert task_active["max"] == 2  # budget.max_parallel_domains == 2
    assert active["max"] <= 2

    budget = _budget(m3_db, res.analysis_id)
    assert sorted(c["purpose"] for c in budget["model_calls"]) == sorted([
        "a02_query_plan", "a03_domain_insight", "a04_domain_insight",
        "a05_domain_insight", "a06_domain_insight", "a07_synthesis", "a08_review",
    ])
    assert budget["model_usage"]["live_calls"] == 7
    assert budget["model_usage"]["degraded_calls"] == 0
    assert budget["used"]["model_calls"] <= budget["limits"]["max_model_calls"]
    assert budget["used"]["tool_calls"] <= budget["limits"]["max_tool_calls"]
    assert all(c["mode"] == "live" and not c["degraded"] for c in budget["model_calls"])

    insights = _insights(m3_db, res.analysis_id)
    assert len(insights) == 4
    by_role = {row["payload_json"]["role_code"]: row for row in insights}
    expected = {
        "A03": ("replenishment", "supply", "a03_domain_insight", "replenishment"),
        "A04": ("fulfillment", "fulfillment", "a04_domain_insight", "fulfillment"),
        "A05": ("voc", "voc", "a05_domain_insight", "voc"),
        "A06": ("contribution", "contribution", "a06_domain_insight", "contribution"),
    }
    assert set(by_role) == set(expected)
    for role_code, (role_name, domain, purpose, action) in expected.items():
        row = by_role[role_code]
        assert row["producer_role"] == role_name
        payload = row["payload_json"]
        assert payload["scene"] == "JOINT"
        assert payload["domain"] == domain
        assert payload["degraded"] is False and payload["degraded_reason"] is None
        assert payload["model"] == {
            "purpose": purpose, "mode": "live", "model": "nvidia/test-model",
        }
        assert payload["headline"]
        assert payload["key_points"] and payload["evidence_refs"]

    messages = _rows(
        m3_db,
        "SELECT from_role, to_role, payload_json FROM agent_messages "
        "WHERE analysis_id=%s AND message_type='domain_result' ORDER BY seq",
        (res.analysis_id,),
    )
    assert len(messages) == 4
    assert {m["from_role"] for m in messages} == {"replenishment", "fulfillment", "voc", "contribution"}
    assert {m["to_role"] for m in messages} == {"synthesis"}
    assert {_json(m["payload_json"])["role_code"] for m in messages} == set(expected)

    # Each domain model call sees only its own domain context.
    domain_contexts = {
        name: ctx for name, ctx in contexts if name in domain_purposes
    }
    for role_code, (_, _, purpose, action) in expected.items():
        ctx = domain_contexts[purpose]
        assert ctx["role_code"] == role_code
        assert ctx["rule_result"]["action"] == action
        assert ctx.get("analysis_detail") is None
        assert ctx["scene"] == "JOINT"
        assert ctx["base_summary"]
        assert ctx["citations"]

    a07_ctx = next(ctx for name, ctx in contexts if name == "a07_synthesis")
    di = a07_ctx.get("domain_insights") or []
    assert [item["role_code"] for item in di] == ["A03", "A04", "A05", "A06"]
    assert all(item["degraded"] is False for item in di)
    assert all(item["headline"] and item["key_points"] for item in di)

    live_report = _report(m3_db, res.analysis_id)
    live_proposal = _proposal(m3_db, res.analysis_id)
    assert live_report["findings"] == rule_report["findings"]
    for key in ("action", "domain", "params"):
        assert live_proposal.get(key) == rule_proposal.get(key)
    interp = live_report.get("interpretation")
    assert isinstance(interp, dict)
    assert interp["scene"] == "JOINT"
    assert interp["model"]["purpose"] == "a07_synthesis"
    assert interp["model"]["mode"] == "live"


def test_joint_live_single_domain_timeout_isolated_and_other_domains_stay_live(m3_db):
    gateway, calls, contexts, _ = _gateway(fail_role="A05")
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.effective_mode == "rule"
    assert res.error_code == "MODEL_TIMEOUT"
    assert set(calls[1:5]) == {
        "a03_domain_insight", "a04_domain_insight", "a05_domain_insight", "a06_domain_insight",
    }
    assert calls[-2:] == ["a07_synthesis", "a08_review"]

    insights = _insights(m3_db, res.analysis_id)
    assert len(insights) == 4
    by_role = {row["payload_json"]["role_code"]: row["payload_json"] for row in insights}
    assert by_role["A05"]["degraded"] is True
    assert by_role["A05"]["degraded_reason"] == "MODEL_TIMEOUT"
    assert by_role["A05"]["model"]["mode"] == "rule_fallback"
    for role_code in ("A03", "A04", "A06"):
        assert by_role[role_code]["degraded"] is False
        assert by_role[role_code]["model"]["mode"] == "live"
        assert by_role[role_code]["degraded_reason"] is None

    budget = _budget(m3_db, res.analysis_id)
    degraded_calls = [c for c in budget["model_calls"] if c["degraded"]]
    assert [c["purpose"] for c in degraded_calls] == ["a05_domain_insight"]
    assert degraded_calls[0]["degraded_reason"] == "MODEL_TIMEOUT"
    assert budget["model_usage"]["live_calls"] == 6
    assert budget["model_usage"]["degraded_calls"] == 1
    for role_purpose in (
        "a03_domain_insight", "a04_domain_insight", "a06_domain_insight",
        "a07_synthesis", "a08_review",
    ):
        call = next(c for c in budget["model_calls"] if c["purpose"] == role_purpose)
        assert call["mode"] == "live" and not call["degraded"]

    a07_ctx = next(ctx for name, ctx in contexts if name == "a07_synthesis")
    di = {item["role_code"]: item for item in a07_ctx.get("domain_insights") or []}
    assert set(di) == {"A03", "A04", "A05", "A06"}
    assert di["A05"]["degraded"] is True
    assert all(di[k]["degraded"] is False for k in ("A03", "A04", "A06"))

    report = _report(m3_db, res.analysis_id)
    assert isinstance(report.get("interpretation"), dict)
    assert report["summary"]
    assert report["facts"]

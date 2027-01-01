# -*- coding: utf-8 -*-
"""M24 Task 5 integration: A08 live review, REVISE loop and hard-check precedence."""
from __future__ import annotations

import json
from collections import Counter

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


def _artifacts(db: str, analysis_id: str):
    rows = _rows(
        db,
        "SELECT kind, payload_json FROM agent_artifacts WHERE analysis_id=%s ORDER BY created_at, artifact_id",
        (analysis_id,),
    )
    return [(r["kind"], _json(r["payload_json"])) for r in rows]


def _task(db: str, analysis_id: str):
    rows = _rows(db, "SELECT budget_json, status FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,))
    return _json(rows[0]["budget_json"]), rows[0]["status"]


def _request(**overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="帮我看看补货建议", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="REPLENISHMENT",
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _valid_a07(ctx):
    base = str(ctx.get("base_summary") or "")[:1200]
    ref = list(ctx.get("citations") or [])[0]
    return {
        "headline": "补货分析解读（只读）",
        "summary": base,
        "key_points": [{"text": base[:300], "evidence_refs": [ref]}],
        "recommendations": [{"text": "请由业务人员核对后再决定是否进入人工审批。", "evidence_refs": [ref]}],
        "decision_cards": [],
        "caveats": ["仅基于当前快照，不自动执行任何写操作。"],
    }


def _gateway(a07_builder, a08_builder, captured=None):
    calls: list[str] = []
    a08_contexts: list[dict] = []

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
            a08_contexts.append(ctx)
            content = a08_builder(ctx, len(a08_contexts))
        else:
            raise AssertionError(system)
        return httpx.Response(200, json={
            "model": "nvidia/test-model",
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
        })

    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", model="nvidia/test-model", max_retries=0),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        rule_handler=default_rule_handler,
    )
    return gateway, calls, a08_contexts


def test_live_a08_sees_interpretation_and_revise_triggers_one_a07_revision(m3_db):
    a07_contexts: list[dict] = []

    def a08(ctx, call_no):
        assert ctx["hard_checks"]["ok"] is True
        assert ctx["can_revise"] is (call_no == 1)
        assert isinstance(ctx["interpretation"], dict)
        assert ctx["scene"] == "REPLENISHMENT"
        if call_no == 1:
            return {
                "verdict": "REVISE",
                "issues": [{"code": "CLARIFY_LIMITATION", "message": "请补充仅基于当前快照的限制说明"}],
            }
        return {"verdict": "PASS", "issues": []}

    gateway, calls, a08_contexts = _gateway(_valid_a07, a08, a07_contexts)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == [
        "a02_query_plan", "a03_domain_insight",
        "a07_synthesis", "a08_review", "a07_synthesis", "a08_review",
    ]
    assert len(a07_contexts) == 2
    first_ctx, second_ctx = a07_contexts
    assert first_ctx["revision"] == 0 and first_ctx["review_issues"] == []
    assert second_ctx["revision"] == 1
    assert second_ctx["review_issues"] == [{
        "code": "CLARIFY_LIMITATION", "message": "请补充仅基于当前快照的限制说明",
    }]
    assert len(a08_contexts) == 2
    assert a08_contexts[0]["interpretation"]["scene"] == "REPLENISHMENT"

    artifacts = _artifacts(m3_db, res.analysis_id)
    kinds = Counter(k for k, _ in artifacts)
    assert kinds["ANALYSIS_REPORT"] == 2 and kinds["REVIEW_VERDICT"] == 2
    reports = [p for k, p in artifacts if k == "ANALYSIS_REPORT"]
    reports.sort(key=lambda r: r["revision"])
    assert [r["revision"] for r in reports] == [0, 1]
    assert reports[1]["revision_notes"] == ["请补充仅基于当前快照的限制说明"]
    assert reports[1]["interpretation"]["model"]["revision"] == 1
    verdicts = [p for k, p in artifacts if k == "REVIEW_VERDICT"]
    assert sorted(v["verdict"] for v in verdicts) == ["PASS", "REVISE"]
    budget, status = _task(m3_db, res.analysis_id)
    assert status == "COMPLETED"
    assert [c["purpose"] for c in budget["model_calls"]] == [
        "a02_query_plan", "a03_domain_insight",
        "a07_synthesis", "a08_review", "a07_synthesis", "a08_review",
    ]
    assert budget["model_usage"]["live_calls"] == 6


def test_live_a08_revise_twice_blocks_with_review_rejected(m3_db):
    def a08(ctx, call_no):
        assert ctx["hard_checks"]["ok"] is True
        return {
            "verdict": "REVISE",
            "issues": [{"code": "NEED_MORE", "message": "证据仍不足"}],
        }

    gateway, calls, a08_contexts = _gateway(_valid_a07, a08)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "BLOCKED"
    assert res.error_code == "REVIEW_REJECTED"
    assert res.verdict == "INSUFFICIENT"
    assert calls == [
        "a02_query_plan", "a03_domain_insight",
        "a07_synthesis", "a08_review", "a07_synthesis", "a08_review",
    ]
    assert [c["can_revise"] for c in a08_contexts] == [True, False]
    artifacts = _artifacts(m3_db, res.analysis_id)
    verdicts = [p for k, p in artifacts if k == "REVIEW_VERDICT"]
    assert len(verdicts) == 2
    blocked_verdict = next(v for v in verdicts if v["verdict"] == "INSUFFICIENT")
    assert "REVISE_LIMIT_REACHED" in {i["code"] for i in blocked_verdict["issues"]}


def test_hard_check_failure_beats_model_pass(m3_db, monkeypatch):
    import app.agents.engine as engine_module

    monkeypatch.setattr(
        engine_module, "evaluate_hard_checks",
        lambda report, bundle, proposal, *a, **kw: {
            "ok": False,
            "issues": [{"code": "CITATION_UNGROUNDED", "message": "硬检查失败"}],
        },
    )

    def a08(ctx, call_no):
        assert ctx["hard_checks"]["ok"] is False
        return {"verdict": "PASS", "issues": []}

    gateway, calls, _ = _gateway(_valid_a07, a08)
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "BLOCKED"
    assert res.verdict == "INSUFFICIENT"
    assert res.error_code == "EVIDENCE_INSUFFICIENT"
    assert calls == [
        "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]
    artifacts = _artifacts(m3_db, res.analysis_id)
    verdicts = [p for k, p in artifacts if k == "REVIEW_VERDICT"]
    assert len(verdicts) == 1
    assert verdicts[0]["verdict"] == "INSUFFICIENT"
    assert "CITATION_UNGROUNDED" in {i["code"] for i in verdicts[0]["issues"]}

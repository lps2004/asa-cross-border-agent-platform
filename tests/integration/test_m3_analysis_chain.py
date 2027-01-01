# -*- coding: utf-8 -*-
"""M3 integration: A01–A08 deterministic analysis chain (rule/scripted/live degradation)."""
from __future__ import annotations

import json
from collections import Counter

import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, sha256_hex
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"
READ_TOOLS = {"get_supply_snapshot", "agentic_retrieve", "nl2sql", "plan_replenishment"}


def _request(**overrides) -> AnalysisRequest:
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="请为 WH-US-01 制定补货建议", warehouse_id="WH-US-01", as_of=AS_OF,
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _rule_engine(db: str) -> AnalysisEngine:
    gateway = ModelGateway(
        ModelConfig(mode="rule"), rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
    )
    return AnalysisEngine(database=db, model_gateway=gateway)


def _scripted_engine(db: str, handler) -> AnalysisEngine:
    gateway = ModelGateway(
        ModelConfig(mode="scripted"), rule_handler=default_rule_handler, scripted_handler=handler,
    )
    return AnalysisEngine(database=db, model_gateway=gateway)


def _json(value):
    if isinstance(value, str):
        return json.loads(value)
    return value


def _rows(db: str, sql: str, params=()):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def test_rule_mode_full_chain_persists_typed_artifacts_and_audit(m3_db):
    db = m3_db
    res = _rule_engine(db).run(_request())
    assert res.status == "COMPLETED"
    assert res.mode == "rule" and res.effective_mode == "rule"
    assert res.error_code is None and res.verdict == "PASS"
    assert res.degraded is False and res.degraded_reason is None
    assert res.report_id and res.report_id.startswith("RPT-")
    assert res.snapshot_id == "SNP-000001"
    assert res.summary == "WH-US-01 共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。"
    assert res.nodes == {
        "coordinator": "COMPLETED", "evidence": "COMPLETED", "replenishment": "COMPLETED",
        "fulfillment": "SKIPPED", "voc": "SKIPPED", "contribution": "SKIPPED",
        "synthesis": "COMPLETED", "review": "COMPLETED",
    }
    kinds = Counter(a["kind"] for a in res.artifacts)
    assert kinds == {
        "EVIDENCE_BUNDLE": 1, "PROPOSAL_BRIEF": 1, "ANALYSIS_REPORT": 1, "REVIEW_VERDICT": 1,
    }
    assert res.usage["used"]["tool_calls"] == 4
    assert res.usage["used"]["model_calls"] == 2

    # analysis_tasks / plan / nodes
    task = _rows(db, "SELECT * FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "COMPLETED"
    assert task["mode"] == "rule"
    assert task["plan_version"] == 1
    assert task["snapshot_id"] == "SNP-000001"
    assert task["report_id"] == res.report_id
    assert task["finished_at"] is not None
    budget = _json(task["budget_json"])
    assert budget["requested_mode"] == "rule"
    assert budget["used"]["tool_calls"] == 4 and budget["used"]["model_calls"] == 2
    assert "error_code" not in budget

    plans = _rows(db, "SELECT * FROM analysis_plans WHERE analysis_id=%s", (res.analysis_id,))
    assert len(plans) == 1
    dag = _json(plans[0]["dag_json"])
    assert dag["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]
    nodes = _rows(db, "SELECT * FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,))
    assert len(nodes) == 8
    by_role = {n["agent_role"]: n for n in nodes}
    for role in ("fulfillment", "voc", "contribution"):
        assert by_role[role]["status"] == "SKIPPED"
        assert by_role[role]["skip_reason"] == "scene_not_selected"
        assert by_role[role]["result_digest"] is None
    for role in ("coordinator", "evidence", "replenishment", "synthesis", "review"):
        node = by_role[role]
        assert node["status"] == "COMPLETED"
        assert node["error_code"] is None
        assert node["started_at"] is not None and node["ended_at"] is not None
        assert len(node["result_digest"]) == 64

    # typed artifacts: digest matches canonical payload, report content grounded
    artifacts = _rows(
        db, "SELECT * FROM agent_artifacts WHERE analysis_id=%s ORDER BY created_at, artifact_id",
        (res.analysis_id,),
    )
    assert len(artifacts) == 4
    by_kind = {}
    for row in artifacts:
        payload = _json(row["payload_json"])
        assert row["digest"] == sha256_hex(canonical_json(payload))
        by_kind[row["kind"]] = payload
    assert by_kind["EVIDENCE_BUNDLE"]["quality"] == {
        "snapshot_id": "SNP-000001", "snapshot_hash": res.snapshot_hash, "status": "READY",
    }
    assert by_kind["PROPOSAL_BRIEF"]["params"]["total_cost_cents"] == 134000
    assert by_kind["PROPOSAL_BRIEF"]["params"]["budget_ok"] is True
    assert len(by_kind["PROPOSAL_BRIEF"]["params"]["suggestions"]) == 6
    assert by_kind["REVIEW_VERDICT"]["verdict"] == "PASS"
    assert by_kind["REVIEW_VERDICT"]["hard_checks"] == {"ok": True, "issues": []}
    report = by_kind["ANALYSIS_REPORT"]
    assert len(report["findings"]) == 6
    assert sum(f["est_cost_cents"] for f in report["findings"]) == 134000
    assert report["revision"] == 0 and report["revision_notes"] == []
    for citation in (
        "sku:SKU-1001:classification", "snapshot:SNP-000001:supply",
        "sql:lineage:inventory_available_total",
    ):
        assert citation in report["citations"]
    assert report["scope"]["snapshot_id"] == "SNP-000001"
    assert report["metrics"][0]["metric_key"] == "inventory_available_total"

    report_rows = _rows(db, "SELECT * FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,))
    assert len(report_rows) == 1
    assert report_rows[0]["report_id"] == res.report_id
    assert report_rows[0]["status"] == "FINAL"
    assert report_rows[0]["snapshot_id"] == "SNP-000001"
    claims = _rows(
        db, "SELECT * FROM report_claims WHERE report_id=%s ORDER BY seq", (res.report_id,),
    )
    claim_types = Counter(c["claim_type"] for c in claims)
    assert claim_types["FACT"] >= 6
    assert claim_types["HYPOTHESIS"] >= 1
    assert claim_types["LIMITATION"] >= 2
    evidence_rows = _rows(db, "SELECT * FROM evidence_refs WHERE analysis_id=%s", (res.analysis_id,))
    assert evidence_rows
    evidence_ids = {e["evidence_id"] for e in evidence_rows}
    assert all(e["owner_type"] == "NODE" and e["valid"] == 1 for e in evidence_rows)
    assert all(e["source_type"] in {"METRIC", "KNOWLEDGE", "SQL", "GRAPH"} for e in evidence_rows)
    assert any(_json(c["evidence_ids_json"]) for c in claims if c["claim_type"] == "FACT")
    for claim in claims:
        assert set(_json(claim["evidence_ids_json"])) <= evidence_ids

    # message ledger ordered, deduplicated, opaque payloads only
    messages = _rows(
        db, "SELECT * FROM agent_messages WHERE analysis_id=%s ORDER BY seq", (res.analysis_id,),
    )
    assert [m["seq"] for m in messages] == list(range(1, len(messages) + 1))
    assert len({m["dedup_key"] for m in messages}) == len(messages)
    msg_types = {m["message_type"] for m in messages}
    for expected in ("task_assignment", "task_skipped", "evidence_ready", "proposal_ready",
                     "review_request", "review_result"):
        assert expected in msg_types
    assert all(len(m["msg_id"]) <= 24 for m in messages)

    # all tool invocations are the 4 read tools on trace_id=analysis_id, no write tool
    audit = _rows(
        db, "SELECT actor, role_code, action, target, trace_id FROM audit_log WHERE trace_id=%s",
        (res.analysis_id,),
    )
    assert len(audit) == 4
    assert {r["target"] for r in audit} == READ_TOOLS
    assert all(r["action"] == "tool_invoke" for r in audit)
    assert all(r["actor"] == "U-2001" for r in audit)
    assert {r["target"] for r in audit}.isdisjoint({
        "stage_replenishment", "stage_refund_change", "apply_change", "verify_change",
    })


def test_scripted_revise_once_then_pass_records_two_reports_and_two_verdicts(m3_db):
    calls = {"a07": 0, "a08": 0}

    def scripted(purpose, messages):
        ctx = json.loads(messages[-1]["content"])
        if purpose == "a07_synthesis":
            calls["a07"] += 1
            return {"summary": ctx["base_summary"]}
        if purpose == "a08_review":
            calls["a08"] += 1
            if calls["a08"] == 1:
                return {
                    "verdict": "REVISE",
                    "issues": [{"code": "MISSING_LIMITATION", "message": "请补充限制说明并重新校验"}],
                }
            return {"verdict": "PASS", "issues": []}
        raise AssertionError(purpose)

    res = _scripted_engine(m3_db, scripted).run(_request())
    assert res.status == "COMPLETED"
    assert res.mode == "scripted" and res.effective_mode == "scripted"
    assert res.verdict == "PASS" and res.error_code is None
    assert calls == {"a07": 2, "a08": 2}
    kinds = Counter(a["kind"] for a in res.artifacts)
    assert kinds == {
        "EVIDENCE_BUNDLE": 1, "PROPOSAL_BRIEF": 1, "ANALYSIS_REPORT": 2, "REVIEW_VERDICT": 2,
    }
    artifacts = _rows(
        m3_db, "SELECT kind, payload_json FROM agent_artifacts WHERE analysis_id=%s ORDER BY created_at, artifact_id",
        (res.analysis_id,),
    )
    verdicts = [_json(r["payload_json"]) for r in artifacts if r["kind"] == "REVIEW_VERDICT"]
    verdict_map = {v["verdict"]: v for v in verdicts}
    assert set(verdict_map) == {"REVISE", "PASS"}
    assert verdict_map["REVISE"]["issues"] == [
        {"code": "MISSING_LIMITATION", "message": "请补充限制说明并重新校验"}
    ]
    reports = [_json(r["payload_json"]) for r in artifacts if r["kind"] == "ANALYSIS_REPORT"]
    reports.sort(key=lambda r: r["revision"])
    assert [r["revision"] for r in reports] == [0, 1]
    assert reports[1]["revision_notes"] == ["请补充限制说明并重新校验"]
    assert any("修订" in item for item in reports[1]["limitations"])
    report_rows = _rows(m3_db, "SELECT * FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,))
    assert len(report_rows) == 1 and report_rows[0]["status"] == "FINAL"
    messages = _rows(
        m3_db, "SELECT message_type, from_role, to_role FROM agent_messages WHERE analysis_id=%s ORDER BY seq",
        (res.analysis_id,),
    )
    msg_types = [m["message_type"] for m in messages]
    assert "review_revise" in msg_types
    assert "revision_submitted" in msg_types
    assert msg_types.count("review_result") == 1


def test_scripted_revise_twice_final_insufficient_blocks_with_review_rejected(m3_db):
    calls = {"a08": 0}

    def scripted(purpose, messages):
        ctx = json.loads(messages[-1]["content"])
        if purpose == "a07_synthesis":
            return {"summary": ctx["base_summary"]}
        calls["a08"] += 1
        return {"verdict": "REVISE", "issues": [{"code": "NEED_MORE", "message": "证据仍不足"}]}

    res = _scripted_engine(m3_db, scripted).run(_request())
    assert res.status == "BLOCKED"
    assert res.error_code == "REVIEW_REJECTED"
    assert res.verdict == "INSUFFICIENT"
    assert calls["a08"] == 2
    kinds = Counter(a["kind"] for a in res.artifacts)
    assert kinds["ANALYSIS_REPORT"] == 2 and kinds["REVIEW_VERDICT"] == 2
    artifacts = _rows(
        m3_db, "SELECT kind, payload_json FROM agent_artifacts WHERE analysis_id=%s ORDER BY created_at, artifact_id",
        (res.analysis_id,),
    )
    verdicts = [_json(r["payload_json"]) for r in artifacts if r["kind"] == "REVIEW_VERDICT"]
    verdict_map = {v["verdict"]: v for v in verdicts}
    assert set(verdict_map) == {"REVISE", "INSUFFICIENT"}
    assert "REVISE_LIMIT_REACHED" in {i["code"] for i in verdict_map["INSUFFICIENT"]["issues"]}
    report_rows = _rows(m3_db, "SELECT status FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,))
    assert report_rows[0]["status"] == "INSUFFICIENT"
    task = _rows(m3_db, "SELECT status, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "BLOCKED"
    assert _json(task["budget_json"])["error_code"] == "REVIEW_REJECTED"
    assert res.usage["used"]["model_calls"] == 4


def test_live_mode_without_api_key_degrades_to_rule_and_never_claims_completed(m3_db):
    gateway = ModelGateway(
        ModelConfig(mode="live", api_key=None),
        rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
    )
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "DEGRADED"
    assert res.mode == "live" and res.effective_mode == "rule"
    assert res.degraded is True
    assert res.degraded_reason == "MODEL_UNAVAILABLE"
    assert res.error_code == "MODEL_UNAVAILABLE"
    assert res.verdict == "PASS"
    task = _rows(m3_db, "SELECT status, mode, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "DEGRADED"
    assert task["mode"] == "live"
    budget = _json(task["budget_json"])
    assert budget["requested_mode"] == "live"
    assert budget["error_code"] == "MODEL_UNAVAILABLE"
    # M24: live mode attempts A01 route, A02 evidence, A03 domain insight, A07 synthesis and A08 review.
    assert budget["used"]["model_calls"] == 5
    assert budget["route_source"] == "rule_fallback"
    report_rows = _rows(m3_db, "SELECT status FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,))
    assert report_rows[0]["status"] == "FINAL"


def test_budget_exhaustion_marks_task_degraded_and_evidence_node_failed(m3_db):
    budget = RunBudget(max_tool_calls=1, max_model_calls=16, timeout_s=120.0)
    res = _rule_engine(m3_db).run(_request(budget=budget))
    assert res.status == "DEGRADED"
    assert res.error_code == "BUDGET_EXHAUSTED"
    assert res.verdict is None
    assert res.report_id is None
    assert "BUDGET_EXHAUSTED" in res.summary
    task = _rows(m3_db, "SELECT status, report_id, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "DEGRADED"
    assert task["report_id"] is None
    payload = _json(task["budget_json"])
    assert payload["error_code"] == "BUDGET_EXHAUSTED"
    assert payload["used"]["tool_calls"] == 1
    nodes = {
        n["agent_role"]: n
        for n in _rows(m3_db, "SELECT * FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,))
    }
    assert nodes["coordinator"]["status"] == "COMPLETED"
    assert nodes["evidence"]["status"] == "FAILED"
    assert nodes["evidence"]["error_code"] == "BUDGET_EXHAUSTED"
    assert nodes["synthesis"]["status"] == "PENDING"
    assert nodes["review"]["status"] == "PENDING"
    assert not any(n["status"] == "RUNNING" for n in nodes.values())
    reports = _rows(m3_db, "SELECT * FROM analysis_reports WHERE analysis_id=%s", (res.analysis_id,))
    assert reports == []


def test_authorization_isolation_and_missing_snapshot(m3_db):
    engine = _rule_engine(m3_db)
    with pytest.raises(AppError) as exc:
        engine.run(_request(tenant_id="TNT-000002", env_id="ENV-000003", user_id="U-2001",
                            warehouse_id="WH-DE-01"))
    assert exc.value.code == ErrorCode.UNAUTHORIZED
    with pytest.raises(AppError) as exc:
        engine.run(_request(tenant_id="TNT-000002", env_id="ENV-000003", user_id="U-3004",
                            warehouse_id="WH-US-01"))
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND
    with pytest.raises(AppError) as exc:
        engine.run(_request(warehouse_id="WH-DE-01"))
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND
    with pytest.raises(AppError) as exc:
        engine.run(_request(user_id="U-1003"))
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND
    with pytest.raises(AppError) as exc:
        engine.run(_request(scope_warehouses=("WH-DE-01",)))
    assert exc.value.code == ErrorCode.FORBIDDEN
    with pytest.raises(AppError) as exc:
        engine.run(_request(mode="scripted"))
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    # Tenant-1 sandbox ENV-000002 has no READY snapshot -> explicit BLOCKED/DATA_INCOMPLETE.
    res = engine.run(_request(env_id="ENV-000002"))
    assert res.status == "BLOCKED"
    assert res.error_code == "DATA_INCOMPLETE"
    task = _rows(m3_db, "SELECT status, snapshot_id, budget_json FROM analysis_tasks WHERE analysis_id=%s", (res.analysis_id,))[0]
    assert task["status"] == "BLOCKED"
    assert task["snapshot_id"] is None
    assert _json(task["budget_json"])["error_code"] == "DATA_INCOMPLETE"
    assert _rows(m3_db, "SELECT * FROM analysis_plans WHERE analysis_id=%s", (res.analysis_id,)) == []
    assert _rows(m3_db, "SELECT * FROM task_nodes WHERE analysis_id=%s", (res.analysis_id,)) == []
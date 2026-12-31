# -*- coding: utf-8 -*-
"""M21 integration: read-only REPLENISHMENT_PLAN analysis (v5 baseline + procurement risks)."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from services.supply.service import SupplyService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"
QUESTION = "请为 WH-US-01 做一份补货规划"
READ_TOOLS = {
    "get_supply_snapshot", "agentic_retrieve", "nl2sql",
    "replenishment_workbench", "procurement_overview",
}


def _request(**overrides) -> AnalysisRequest:
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question=QUESTION, warehouse_id="WH-US-01", as_of=AS_OF,
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _rule_engine(db: str) -> AnalysisEngine:
    gateway = ModelGateway(
        ModelConfig(mode="rule"), rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
    )
    return AnalysisEngine(database=db, model_gateway=gateway)


def _rows(db: str, sql: str, params=()):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _counts(tables: tuple[str, ...], db: str) -> dict[str, int]:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            out = {}
            for table in tables:
                cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                out[table] = int(cur.fetchone()[0])
            return out
    finally:
        conn.close()


def _seed_procurement(supply_db: str) -> None:
    conn = connect_root(supply_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO purchase_orders (po_no, idempotency_key, change_id, supplier_id, warehouse_id, "
                "currency, total_amount_cents, status, expected_arrival_date, request_hash, operator, via, created_at) "
                "VALUES ('PO-M21-0001','M21-TEST-01','M21-TEST-01','SUP-01','WH-US-01','USD',6000,'DRAFT',"
                "%s,%s,'U-2001','replenish_agent',%s)",
                (date(2026, 12, 26), "a" * 64, datetime(2026, 12, 15, 10, 0)),
            )
            po_id = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO purchase_order_lines (purchase_order_id, line_no, sku_id, qty, "
                "unit_cost_cents, line_amount_cents) VALUES (%s,1,'SKU-1001',10,600,6000)",
                (po_id,),
            )
    finally:
        conn.close()


def _artifact_payload(db: str, analysis_id: str, kind: str) -> list[dict]:
    rows = _rows(
        db,
        "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind=%s "
        "ORDER BY created_at, artifact_id",
        (analysis_id, kind),
    )
    out = []
    for row in rows:
        value = row["payload_json"]
        out.append(json.loads(value) if isinstance(value, str) else value)
    return out


def _has_forbidden_key(value) -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"staged", "change_id", "applied"}:
                return key
            found = _has_forbidden_key(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _has_forbidden_key(child)
            if found:
                return found
    return None


def test_rule_mode_planning_uses_v5_quantities_supplier_risk_and_no_writes(m3_db, m4_env):
    db = m3_db
    _seed_procurement(m4_env["supply_db"])
    control_before = _counts(("changes", "gates", "tasks", "executions", "audit_log"), m4_env["control_db"])
    supply_before = _counts(("purchase_orders", "purchase_order_lines", "replenish_executions"), m4_env["supply_db"])

    res = _rule_engine(db).run(_request())
    assert res.status == "COMPLETED"
    assert res.mode == "rule" and res.effective_mode == "rule"
    assert res.verdict == "PASS" and res.error_code is None
    assert res.nodes["replenishment"] == "COMPLETED"
    assert res.nodes["synthesis"] == "COMPLETED" and res.nodes["review"] == "COMPLETED"
    assert Counter(a["kind"] for a in res.artifacts) == {
        "EVIDENCE_BUNDLE": 1, "PROPOSAL_BRIEF": 1, "ANALYSIS_REPORT": 1, "REVIEW_VERDICT": 1,
    }
    assert "SP-2027-04-v5" in res.summary and "正建议" in res.summary

    proposal = _artifact_payload(db, res.analysis_id, "PROPOSAL_BRIEF")[0]
    params = proposal["params"]
    v5 = SupplyService(database=m4_env["supply_db"]).replenishment_workbench("WH-US-01", as_of=AS_OF)
    expected = [{
        "sku_id": s["sku_id"], "classification": s["classification"],
        "suggested_qty": int(s["suggested_qty"]), "transport": s["transport"],
        "est_cost_cents": int(s["est_cost_cents"]),
    } for s in v5["suggestions"]]
    assert params["suggestions"] == expected
    assert [s["sku_id"] for s in expected] == ["SKU-1001", "SKU-1003", "SKU-1005", "SKU-1007", "SKU-1009", "SKU-1011"]
    assert [s["suggested_qty"] for s in expected] == [40, 40, 10, 10, 20, 20]
    assert proposal["calc_id"] == v5["plan_calc_id"]
    assert proposal["policy_version"] == "SP-2027-04-v5"
    assert params["policy_version"] == "SP-2027-04-v5"
    assert params["total_cost_cents"] == v5["total_cost_cents"]
    assert params["budget_cents"] == v5["budget_cents"]
    assert params["budget_ok"] is True
    planning = params["planning"]
    assert planning["policy_version"] == "SP-2027-04-v5"
    assert planning["scope_basis"] == "V5_WORKBENCH_POSITIVE_SUGGESTIONS"
    assert planning["blocked_sku_ids"] == [] and planning["blocked_skus"] == []
    assert planning["base_summary"].startswith("WH-US-01 基于 SP-2027-04-v5")
    assert planning["risk_notes"] and planning["recommended_actions"]
    assert any("不改写数量" in action for action in planning["recommended_actions"])
    risks = {r["supplier_id"]: r for r in planning["supplier_risks"]}
    assert "SUP-01" in risks
    sup01 = risks["SUP-01"]
    assert sup01["status"] == "INSUFFICIENT_SAMPLE"
    assert sup01["score"] is None and sup01["on_time_rate_bps"] is None
    assert sup01["min_sample"] >= 3 and sup01["sample_size"] < sup01["min_sample"]
    assert sup01["risk_notes"] and "不评分" in " ".join(sup01["risk_notes"])

    report = _artifact_payload(db, res.analysis_id, "ANALYSIS_REPORT")[0]
    assert report["title"] == "WH-US-01 补货规划报告（v5 规则基准 + 履约风险）"
    assert report["findings"] == [
        {
            "sku_id": s["sku_id"], "classification": s["classification"],
            "suggested_qty": s["suggested_qty"], "transport": s["transport"],
            "est_cost_cents": s["est_cost_cents"], "citation": report["findings"][0]["citation"],
        }
        for s in expected
    ]
    facts = "\n".join(report["facts"])
    assert "基准口径" in facts and "预算结论" in facts
    assert "样本不足或未评分" in facts and "不输出分数" in facts
    assert "不改写 v5 数量" in "\n".join(report["limitations"])
    assert "不冻结/审批/执行" in "\n".join(report["limitations"])
    assert report["citations"]
    assert _has_forbidden_key(proposal) is None
    assert _has_forbidden_key(report) is None

    audit = _rows(
        db,
        "SELECT actor, role_code, action, target, trace_id FROM audit_log WHERE trace_id=%s",
        (res.analysis_id,),
    )
    assert {row["target"] for row in audit} == READ_TOOLS
    assert all(row["action"] == "tool_invoke" for row in audit)
    assert all(row["actor"] == "U-2001" for row in audit)
    assert {row["target"] for row in audit}.isdisjoint({
        "stage_replenishment", "stage_refund_change", "stage_address_change",
        "stage_internal_ticket", "apply_change", "verify_change",
    })
    assert _counts(("changes", "gates", "tasks", "executions", "audit_log"), m4_env["control_db"]) == control_before
    assert _counts(("purchase_orders", "purchase_order_lines", "replenish_executions"), m4_env["supply_db"]) == supply_before


def test_scripted_planning_completes_and_legacy_replenishment_scene_stays_frozen(m3_db, m4_env):
    calls = {"a07": 0, "a08": 0}

    def scripted(purpose, messages):
        ctx = json.loads(messages[-1]["content"])
        if purpose == "a07_synthesis":
            calls["a07"] += 1
            return {"summary": "润色：" + ctx["base_summary"]}
        calls["a08"] += 1
        return default_rule_handler(purpose, messages)

    gateway = ModelGateway(
        ModelConfig(mode="scripted"), rule_handler=default_rule_handler, scripted_handler=scripted,
    )
    res = AnalysisEngine(database=m3_db, model_gateway=gateway).run(_request())
    assert res.status == "COMPLETED" and res.mode == "scripted" and res.effective_mode == "scripted"
    assert res.verdict == "PASS"
    assert calls == {"a07": 1, "a08": 1}
    report = _artifact_payload(m3_db, res.analysis_id, "ANALYSIS_REPORT")[0]
    assert report["title"] == "WH-US-01 补货规划报告（v5 规则基准 + 履约风险）"
    assert report["summary"].startswith("润色：WH-US-01 基于 SP-2027-04-v5")
    proposal = _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")[0]
    assert len(proposal["params"]["suggestions"]) == 6
    assert proposal["params"]["planning"]["policy_version"] == "SP-2027-04-v5"

    # Frozen legacy scene keeps old v1 policy, old summary and no planning block.
    legacy = _rule_engine(m3_db).run(_request(question="请为 WH-US-01 制定补货建议"))
    assert legacy.status == "COMPLETED" and legacy.verdict == "PASS"
    assert legacy.summary == "WH-US-01 共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。"
    legacy_proposal = _artifact_payload(m3_db, legacy.analysis_id, "PROPOSAL_BRIEF")[0]
    assert legacy_proposal["policy_version"] == "SP-2026-12-v1"
    assert "planning" not in legacy_proposal["params"]
    assert sum(s["est_cost_cents"] for s in legacy_proposal["params"]["suggestions"]) == 134000

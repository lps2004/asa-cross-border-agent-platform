# -*- coding: utf-8 -*-
"""M22 integration: read-only PRODUCT_SELECTION agent (overview + demo market selection)."""
from __future__ import annotations

import json
from collections import Counter

import pytest

import services.operations.market_snapshot as market_snapshot_module
from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from services.operations.service import OperationsService
from services.supply.service import SupplyService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"
QUESTION = "请做 WH-US-01 的选品评估"
READ_TOOLS = {
    "get_supply_snapshot", "agentic_retrieve", "nl2sql",
    "operations_overview", "selection_candidates",
}
FORBIDDEN_KEYS = {"staged", "change_id", "applied", "write_actions", "approval", "execution_id"}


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


def _find_forbidden_key(value) -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_KEYS:
                return key
            found = _find_forbidden_key(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_forbidden_key(child)
            if found:
                return found
    return None


def _core(candidate: dict) -> dict:
    return {
        "offer_id": candidate["offer_id"],
        "matched_sku_id": candidate["matched_sku_id"],
        "recommendation": candidate["recommendation"],
        "score_total": candidate["score_total"],
        "score_breakdown": candidate["score_breakdown"],
        "missing_dimensions": candidate["missing_dimensions"],
    }


def test_rule_mode_selection_matches_api_and_never_writes(m3_db, m4_env):
    db = m3_db
    control_before = _counts(("changes", "gates", "tasks", "executions", "audit_log"), m4_env["control_db"])
    supply_before = _counts(("purchase_orders", "purchase_order_lines", "replenish_executions"), m4_env["supply_db"])
    trade_before = _counts(("orders", "order_items"), m4_env["trade_db"])

    res = _rule_engine(db).run(_request())
    assert res.status == "COMPLETED"
    assert res.mode == "rule" and res.effective_mode == "rule"
    assert res.verdict == "PASS" and res.error_code is None
    assert res.nodes["replenishment"] == "COMPLETED"
    assert res.nodes["synthesis"] == "COMPLETED" and res.nodes["review"] == "COMPLETED"
    assert Counter(a["kind"] for a in res.artifacts) == {
        "EVIDENCE_BUNDLE": 1, "PROPOSAL_BRIEF": 1, "ANALYSIS_REPORT": 1, "REVIEW_VERDICT": 1,
    }
    assert "演示市场快照" in res.summary
    assert "不自动改价" in res.summary

    supply_snapshot = SupplyService(database=m4_env["supply_db"]).get_snapshot("WH-US-01")
    selection_api = OperationsService(
        supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
    ).selection("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001", window_days=30)
    expected_core = [_core(c) for c in selection_api["candidates"]]
    assert len(expected_core) == 12

    proposal = _artifact_payload(db, res.analysis_id, "PROPOSAL_BRIEF")[0]
    assert proposal["action"] == "product_selection"
    assert proposal["domain"] == "product_selection"
    assert proposal["calc_id"].startswith("CALC-M22-")
    assert proposal["policy_version"] == "SELECTION-2027-01-v1"
    assert proposal["snapshot_version"] == supply_snapshot["snapshot_version"]
    assert proposal["snapshot_hash"] == supply_snapshot["snapshot_hash"]
    assert proposal["target"]["warehouse_id"] == "WH-US-01"
    assert proposal["target"]["sku_ids"] == sorted({
        c["matched_sku_id"] for c in expected_core if c["matched_sku_id"]
    })
    sel = proposal["params"]["selection"]
    assert sel["snapshot_id"] == f"SUPPLY-v{supply_snapshot['snapshot_version']}"
    assert sel["market_snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert sel["market_as_of"] == "2026-12-28T12:00:00+08:00"
    assert sel["window_days"] == 30
    assert sel["weights"] == {"demand": 30, "competition": 25, "margin": 25, "supply": 10, "risk": 10}
    assert sum(sel["weights"].values()) == 100
    assert sel["candidates"] == expected_core
    assert "不自动改价" in sel["disclaimer"] and "演示" in sel["disclaimer"]
    assert any(c.startswith("market_snapshot:MKT-DEMO-2026-12-28-01:as_of") for c in proposal["evidence_refs"])
    assert _find_forbidden_key(proposal) is None

    by_offer = {c["offer_id"]: c for c in sel["candidates"]}
    assert by_offer["OFR-US-011"]["recommendation"] == "WATCH"
    assert by_offer["OFR-US-011"]["score_total"] == 58
    assert by_offer["OFR-US-012"]["recommendation"] == "AVOID"
    assert by_offer["OFR-US-012"]["score_total"] == 49
    assert by_offer["OFR-US-001"]["matched_sku_id"] == "SKU-1001"
    assert "supply" in by_offer["OFR-US-001"]["missing_dimensions"]

    report = _artifact_payload(db, res.analysis_id, "ANALYSIS_REPORT")[0]
    assert report["title"] == "WH-US-01 选品评估报告（演示市场快照）"
    assert report["scope"]["market_snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert report["scope"]["policy_version"] == "SELECTION-2027-01-v1"
    assert len(report["findings"]) == 12
    assert [
        (f["offer_id"], f["matched_sku_id"], f["recommendation"], f["score_total"])
        for f in report["findings"]
    ] == [
        (c["offer_id"], c["matched_sku_id"], c["recommendation"], c["score_total"])
        for c in expected_core
    ]
    assert all(f["citation"] in report["citations"] for f in report["findings"])
    assert all(f["citation"] in proposal["evidence_refs"] for f in report["findings"])
    facts = "\n".join(report["facts"])
    assert "MKT-DEMO-2026-12-28-01" in facts and "非真实抓取" in facts
    assert "低数据候选" in facts and "缺失维度" in facts
    limitations = "\n".join(report["limitations"])
    for phrase in ("非真实抓取", "估算", "改价", "上架", "补货", "审批", "执行", "INCOMPLETE"):
        assert phrase in limitations
    assert _find_forbidden_key(report) is None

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
    assert _counts(("orders", "order_items"), m4_env["trade_db"]) == trade_before


def test_scripted_selection_completes_without_changing_candidates(m3_db):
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
    proposal = _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")[0]
    assert report["title"] == "WH-US-01 选品评估报告（演示市场快照）"
    assert report["summary"].startswith("润色：WH-US-01 选品评估（演示市场快照")
    assert len(proposal["params"]["selection"]["candidates"]) == 12
    assert len(report["findings"]) == 12


def test_missing_and_corrupt_market_snapshot_blocks_with_no_fabricated_candidates(m3_db, m4_env, tmp_path, monkeypatch):
    missing = tmp_path / "missing-market.json"
    monkeypatch.setattr(market_snapshot_module, "DEFAULT_MARKET_SNAPSHOT_PATH", missing)
    res = _rule_engine(m3_db).run(_request())
    assert res.status == "BLOCKED"
    assert res.error_code == ErrorCode.DATA_INCOMPLETE.value
    assert res.verdict is None
    assert not _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res.analysis_id, "ANALYSIS_REPORT")

    corrupt = tmp_path / "corrupt-market.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(market_snapshot_module, "DEFAULT_MARKET_SNAPSHOT_PATH", corrupt)
    res2 = _rule_engine(m3_db).run(_request())
    assert res2.status == "BLOCKED"
    assert res2.error_code == ErrorCode.DATA_INCOMPLETE.value
    assert res2.verdict is None
    assert not _artifact_payload(m3_db, res2.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res2.analysis_id, "ANALYSIS_REPORT")


def test_tenant2_has_no_demo_market_snapshot_and_blocks_without_leaking(m3_db):
    res = _rule_engine(m3_db).run(_request(
        tenant_id="TNT-000002", env_id="ENV-000003", user_id="U-3004", warehouse_id="WH-DE-01",
    ))
    assert res.status == "BLOCKED"
    assert res.error_code == ErrorCode.OBJECT_NOT_FOUND.value
    assert res.verdict is None
    assert not _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res.analysis_id, "ANALYSIS_REPORT")
    assert "MKT-DEMO" not in (res.summary or "")


def test_legacy_replenishment_scene_does_not_regress(m3_db):
    res = _rule_engine(m3_db).run(_request(question="请为 WH-US-01 制定补货建议"))
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    assert res.summary == "WH-US-01 共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。"
    proposal = _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")[0]
    assert proposal["action"] == "replenishment"
    assert proposal["policy_version"] == "SP-2026-12-v1"
    assert "planning" not in proposal["params"]

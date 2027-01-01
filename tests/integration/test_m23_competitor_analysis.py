# -*- coding: utf-8 -*-
"""M23 integration: read-only COMPETITOR_DIFF agent (overview + demo competitor diff)."""
from __future__ import annotations

import json
from collections import Counter

import pytest

import services.operations.competitor_profile as competitor_profile_module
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
QUESTION = "请分析 WH-US-01 的竞品差异并给出调整建议"
READ_TOOLS = {
    "get_supply_snapshot", "operations_overview", "competitor_diff",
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


def _expected_rows(diff: dict) -> list[dict]:
    return [
        {
            "sku_id": r["sku_id"],
            "positioning": r["positioning"],
            "price_gap_vs_lowest_bps": r["price_comparison"]["own_vs_lowest_bps"],
            "suggestion_codes": [s["code"] for s in r["suggestions"]],
            "pending_match_count": r["pending_offer_count"],
        }
        for r in diff["rows"]
    ]


def test_rule_mode_competitor_diff_matches_api_and_never_writes(m3_db, m4_env):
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
    assert "竞品差异" in res.summary
    assert "人工确认" in res.summary and "不自动改价" in res.summary

    supply_snapshot = SupplyService(database=m4_env["supply_db"]).get_snapshot("WH-US-01")
    diff_api = OperationsService(
        supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
    ).competitor_diff("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001", window_days=30)
    expected_rows = _expected_rows(diff_api)
    assert len(expected_rows) == 8

    proposal = _artifact_payload(db, res.analysis_id, "PROPOSAL_BRIEF")[0]
    assert proposal["action"] == "competitor_diff" and proposal["domain"] == "competitor_diff"
    assert proposal["calc_id"].startswith("CALC-M23-")
    assert proposal["policy_version"] == "COMPETITOR-2027-01-v1"
    assert proposal["snapshot_version"] == supply_snapshot["snapshot_version"]
    assert proposal["snapshot_hash"] == supply_snapshot["snapshot_hash"]
    assert proposal["target"]["warehouse_id"] == "WH-US-01"
    assert proposal["target"]["sku_ids"] == sorted(r["sku_id"] for r in expected_rows)
    comp = proposal["params"]["competitor"]
    assert comp["snapshot_id"] == f"SUPPLY-v{supply_snapshot['snapshot_version']}"
    assert comp["market_snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert comp["market_as_of"] == "2026-12-28T12:00:00+08:00"
    assert comp["window_days"] == 30
    assert comp["policy_version"] == "COMPETITOR-2027-01-v1"
    assert comp["match_confidence_threshold"] == 0.75
    assert comp["high_priority_suggestion_count"] == diff_api["summary"]["high_priority_suggestion_count"] == 4
    assert comp["rows"] == expected_rows
    assert comp["pending_match_count"] == 2
    assert comp["unmatched_offer_count"] == 2
    assert "人工确认" in comp["disclaimer"] and "不自动改价" in comp["disclaimer"]
    assert "market_snapshot:MKT-DEMO-2026-12-28-01:as_of" in proposal["evidence_refs"]
    assert "own_profile:OWN-DEMO-2026-12-28-01:as_of" in proposal["evidence_refs"]
    assert any(c == "market:MKT-DEMO-2026-12-28-01:OFR-US-002" for c in proposal["evidence_refs"])
    assert _find_forbidden_key(proposal) is None

    report = _artifact_payload(db, res.analysis_id, "ANALYSIS_REPORT")[0]
    assert report["title"] == "WH-US-01 竞品差异与调整建议报告（演示市场快照）"
    assert report["scope"]["market_snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert report["scope"]["policy_version"] == "COMPETITOR-2027-01-v1"
    assert len(report["findings"]) == 8
    assert [
        (f["sku_id"], f["positioning"], f["suggestion_codes"])
        for f in report["findings"]
    ] == [
        (r["sku_id"], r["positioning"], r["suggestion_codes"])
        for r in expected_rows
    ]
    assert all(f["citation"] in report["citations"] for f in report["findings"])
    assert all(f["citation"] in proposal["evidence_refs"] for f in report["findings"])
    facts = "\n".join(report["facts"])
    assert "MKT-DEMO-2026-12-28-01" in facts and "非真实抓取" in facts
    assert "0.75" in facts and "低置信度待人工确认 2 条" in facts
    assert "高优先级 4 条" in facts and "高优先级 4 条" in report["summary"]
    bundle = _artifact_payload(db, res.analysis_id, "EVIDENCE_BUNDLE")[0]
    assert [item["type"] for item in bundle["items"]] == ["METRIC", "METRIC"]
    assert all("inventory_available_total" not in json.dumps(item, ensure_ascii=False)
               for item in bundle["items"])
    assert all("补货策略" not in str(item.get("summary") or "") for item in bundle["items"])
    assert not any("inventory_available_total" in citation for citation in report["citations"])
    assert not any("inventory_available_total" in citation for citation in proposal["evidence_refs"])
    limitations = "\n".join(report["limitations"])
    for phrase in ("非真实抓取", "估算", "人工确认", "改价", "上架", "补货", "审批", "执行"):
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


def test_scripted_competitor_diff_completes_without_changing_conclusions(m3_db):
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
    assert report["title"] == "WH-US-01 竞品差异与调整建议报告（演示市场快照）"
    assert report["summary"].startswith("润色：WH-US-01 竞品差异与调整建议（演示市场快照")
    assert len(proposal["params"]["competitor"]["rows"]) == 8
    assert len(report["findings"]) == 8


def test_missing_and_corrupt_files_block_without_fabricated_conclusions(m3_db, tmp_path, monkeypatch):
    monkeypatch.setattr(competitor_profile_module, "DEFAULT_OWN_PROFILE_PATH", tmp_path / "missing-own.json")
    res = _rule_engine(m3_db).run(_request())
    assert res.status == "BLOCKED"
    assert res.error_code == ErrorCode.DATA_INCOMPLETE.value
    assert res.verdict is None
    assert not _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res.analysis_id, "ANALYSIS_REPORT")

    monkeypatch.undo()
    corrupt_own = tmp_path / "corrupt-own.json"
    corrupt_own.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(competitor_profile_module, "DEFAULT_OWN_PROFILE_PATH", corrupt_own)
    res2 = _rule_engine(m3_db).run(_request())
    assert res2.status == "BLOCKED"
    assert res2.error_code == ErrorCode.DATA_INCOMPLETE.value
    assert res2.verdict is None
    assert not _artifact_payload(m3_db, res2.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res2.analysis_id, "ANALYSIS_REPORT")

    monkeypatch.undo()
    monkeypatch.setattr(market_snapshot_module, "DEFAULT_MARKET_SNAPSHOT_PATH", tmp_path / "missing-market.json")
    res3 = _rule_engine(m3_db).run(_request())
    assert res3.status == "BLOCKED"
    assert res3.error_code == ErrorCode.DATA_INCOMPLETE.value
    assert res3.verdict is None
    assert not _artifact_payload(m3_db, res3.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res3.analysis_id, "ANALYSIS_REPORT")


def test_tenant2_has_no_demo_competitor_snapshot_and_blocks_without_leaking(m3_db):
    res = _rule_engine(m3_db).run(_request(
        tenant_id="TNT-000002", env_id="ENV-000003", user_id="U-3004", warehouse_id="WH-DE-01",
        question="请分析 WH-DE-01 的竞品差异",
    ))
    assert res.status == "BLOCKED"
    assert res.error_code == ErrorCode.OBJECT_NOT_FOUND.value
    assert res.verdict is None
    assert not _artifact_payload(m3_db, res.analysis_id, "PROPOSAL_BRIEF")
    assert not _artifact_payload(m3_db, res.analysis_id, "ANALYSIS_REPORT")
    assert "MKT-DEMO" not in (res.summary or "") and "OWN-DEMO" not in (res.summary or "")


def test_legacy_product_selection_scene_does_not_regress(m3_db, m4_env):
    res = _rule_engine(m3_db).run(_request(
        question="请做 WH-US-01 的选品评估", scene="PRODUCT_SELECTION",
    ))
    assert res.status == "COMPLETED" and res.verdict == "PASS"
    report = _artifact_payload(m3_db, res.analysis_id, "ANALYSIS_REPORT")[0]
    assert report["title"] == "WH-US-01 选品评估报告（演示市场快照）"
    assert len(report["findings"]) == 12

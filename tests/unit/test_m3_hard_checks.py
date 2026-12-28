# -*- coding: utf-8 -*-
"""M3 unit: A08 hard checks and verdict combination (model PASS cannot override hard fail)."""
from __future__ import annotations

import copy

from app.agents.engine import combine_review_verdict, evaluate_hard_checks


def _fixtures():
    bundle = {
        "items": [{
            "type": "METRIC", "source_id": "snapshot:SNP-000001", "source_version": "v1",
            "citation": "snapshot:SNP-000001:supply", "summary": "快照读取成功", "payload": {},
        }, {
            "type": "SQL", "source_id": "nl2sql:inventory_available_total", "source_version": "v1",
            "citation": "sql:lineage:inventory_available_total", "summary": "指标查询",
            "payload": {"rows": [{"value": "480.000000", "unit": "qty"}]},
        }],
        "gaps": [],
        "quality": {"snapshot_id": "SNP-000001", "snapshot_hash": "b" * 64, "status": "READY"},
    }
    proposal = {
        "action": "replenishment", "domain": "supply",
        "target": {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
        "params": {
            "suggestions": [{
                "sku_id": "SKU-1001", "classification": "STOCKOUT_RISK",
                "suggested_qty": 30, "transport": "air", "est_cost_cents": 36000,
            }],
            "total_cost_cents": 36000, "budget_cents": 300000, "budget_ok": True,
            "policy_version": "SP-2026-12-v1",
        },
        "calc_id": "CALC-1", "policy_version": "SP-2026-12-v1", "snapshot_version": 1,
        "snapshot_hash": "b" * 64, "expected_payload_hash": "c" * 64,
        "evidence_refs": ["sku:SKU-1001:classification"],
    }
    report = {
        "title": "WH-US-01 补货分析报告", "summary": "共 1 个 SKU 建议补货。",
        "facts": ["SKU-1001 建议补货 30 件。"], "hypotheses": ["假设不变时有效。"],
        "limitations": ["仅基于固定快照。"],
        "findings": [{
            "sku_id": "SKU-1001", "classification": "STOCKOUT_RISK", "suggested_qty": 30,
            "transport": "air", "est_cost_cents": 36000, "citation": "sku:SKU-1001:classification",
        }],
        "metrics": [{
            "metric_key": "inventory_available_total", "value": "480.000000",
            "unit": "qty", "citation": "sql:lineage:inventory_available_total",
        }],
        "citations": [
            "sku:SKU-1001:classification", "snapshot:SNP-000001:supply",
            "sql:lineage:inventory_available_total",
        ],
        "scope": {
            "tenant_id": "TNT-000001", "env_id": "ENV-000001", "warehouse_id": "WH-US-01",
            "sku_ids": [], "snapshot_id": "SNP-000001", "policy_version": "SP-2026-12-v1",
            "as_of": "2026-12-28T12:00:00+08:00",
        },
        "evidence_bundle_artifact_id": "ART-EV", "proposal_brief_artifact_id": "ART-PR",
        "revision": 0, "revision_notes": [],
    }
    return report, bundle, proposal


def _codes(result: dict) -> set[str]:
    return {i["code"] for i in result["issues"]}


def test_valid_grounded_report_passes_hard_checks():
    report, bundle, proposal = _fixtures()
    result = evaluate_hard_checks(report, bundle, proposal)
    assert result == {"ok": True, "issues": []}


def test_tampered_citation_and_findings_fail_hard_checks():
    report, bundle, proposal = _fixtures()
    report["citations"] = report["citations"] + ["made:up:citation"]
    assert "CITATION_UNGROUNDED" in _codes(evaluate_hard_checks(report, bundle, proposal))

    report, bundle, proposal = _fixtures()
    report["findings"][0]["suggested_qty"] = 999
    assert "FINDINGS_MISMATCH" in _codes(evaluate_hard_checks(report, bundle, proposal))

    report, bundle, proposal = _fixtures()
    report["findings"][0]["citation"] = "sku:SKU-9999:classification"
    result = evaluate_hard_checks(report, bundle, proposal)
    assert "FINDING_CITATION_UNKNOWN" in _codes(result)
    assert not result["ok"]


def test_missing_scope_limitation_and_snapshot_fields_fail():
    report, bundle, proposal = _fixtures()
    report["limitations"] = []
    assert "MISSING_LIMITATION" in _codes(evaluate_hard_checks(report, bundle, proposal))

    report, bundle, proposal = _fixtures()
    report["scope"].pop("policy_version")
    assert "SCOPE_INCOMPLETE" in _codes(evaluate_hard_checks(report, bundle, proposal))

    report, bundle, proposal = _fixtures()
    proposal["snapshot_hash"] = "d" * 64
    assert "SNAPSHOT_MISMATCH" in _codes(evaluate_hard_checks(report, bundle, proposal))

    report, bundle, proposal = _fixtures()
    bundle["items"] = []
    result = evaluate_hard_checks(report, bundle, proposal)
    assert "EVIDENCE_MISSING" in _codes(result)
    assert "CITATION_UNGROUNDED" in _codes(result)  # snapshot/SQL citations no longer grounded


def test_proposal_with_write_fields_is_rejected():
    report, bundle, proposal = _fixtures()
    proposal["staged"] = True
    result = evaluate_hard_checks(report, bundle, proposal)
    assert "WRITE_IN_PROPOSAL" in _codes(result)


def test_model_pass_cannot_override_hard_failure():
    report, bundle, proposal = _fixtures()
    report["citations"] = ["made:up:citation"]
    hard = evaluate_hard_checks(report, bundle, proposal)
    assert hard["ok"] is False
    verdict, issues = combine_review_verdict(hard, "PASS", [], can_revise=True)
    assert verdict == "INSUFFICIENT"
    codes = {i["code"] for i in issues}
    assert "CITATION_MISSING" not in codes
    assert "CITATION_UNGROUNDED" in codes


def test_model_revise_kept_when_hard_checks_pass_and_limited_to_once():
    hard = {"ok": True, "issues": []}
    issue = [{"code": "MISSING_LIMITATION", "message": "请补充限制说明"}]
    verdict, issues = combine_review_verdict(hard, "REVISE", issue, can_revise=True)
    assert verdict == "REVISE" and issues == issue
    verdict2, issues2 = combine_review_verdict(hard, "REVISE", issue, can_revise=False)
    assert verdict2 == "INSUFFICIENT"
    assert "REVISE_LIMIT_REACHED" in {i["code"] for i in issues2}
    verdict3, _ = combine_review_verdict(hard, "PASS", [], can_revise=True)
    assert verdict3 == "PASS"


def test_hard_checks_do_not_mutate_inputs():
    report, bundle, proposal = _fixtures()
    snapshot = copy.deepcopy((report, bundle, proposal))
    evaluate_hard_checks(report, bundle, proposal)
    assert (report, bundle, proposal) == snapshot
# -*- coding: utf-8 -*-
"""M22 unit: selection artifact schemas and deterministic A08 hard checks."""
from __future__ import annotations

import copy

from app.agents.artifacts import validate_artifact
from app.agents.contracts import evaluate_hard_checks

MARKET_ID = "MKT-DEMO-2026-12-28-01"
CITATION = f"market:{MARKET_ID}:OFR-US-001"
MARKET_CITATION = f"market_snapshot:{MARKET_ID}:as_of"


def _sample() -> tuple[dict, dict, dict]:
    candidate = {
        "offer_id": "OFR-US-001",
        "matched_sku_id": "SKU-1001",
        "recommendation": "PRIORITIZE",
        "score_total": 80,
        "score_breakdown": {"demand": 90, "competition": 55, "margin": 90, "supply": None, "risk": None},
        "missing_dimensions": ["supply", "risk"],
    }
    proposal = {
        "action": "product_selection",
        "domain": "product_selection",
        "target": {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
        "params": {
            "selection": {
                "snapshot_id": "SUPPLY-v1",
                "market_snapshot_id": MARKET_ID,
                "market_as_of": "2026-12-28T12:00:00+08:00",
                "window_days": 30,
                "weights": {"demand": 30, "competition": 25, "margin": 25, "supply": 10, "risk": 10},
                "candidates": [candidate],
                "disclaimer": "演示合成市场快照，非真实抓取；只做选品建议，不自动改价/上架/补货/审批/执行。",
            },
        },
        "calc_id": "CALC-M22-TEST",
        "policy_version": "SELECTION-2027-01-v1",
        "snapshot_version": 1,
        "snapshot_hash": "a" * 64,
        "expected_payload_hash": "b" * 64,
        "evidence_refs": [MARKET_CITATION, CITATION],
    }
    bundle = {
        "items": [{
            "type": "METRIC",
            "source_id": f"market:{MARKET_ID}",
            "source_version": "2026-12-28T12:00:00+08:00",
            "citation": MARKET_CITATION,
            "summary": "演示市场快照",
            "payload": {"market_snapshot_id": MARKET_ID},
        }],
        "gaps": [],
        "quality": {"snapshot_id": "SNP-000001", "snapshot_hash": "a" * 64, "status": "READY"},
    }
    report = {
        "title": "WH-US-01 选品评估报告（演示市场快照）",
        "summary": "演示市场快照选品评估",
        "facts": ["候选 OFR-US-001 档位 PRIORITIZE，总分 80。"],
        "hypotheses": ["固定快照下排序成立。"],
        "limitations": [
            "演示合成市场快照，非真实抓取。",
            "毛利为商品成本估算，不等同贡献毛利。",
            "只做选品辅助排序，不自动改价、上架、下架、补货、审批或执行。",
        ],
        "findings": [{
            "offer_id": "OFR-US-001",
            "matched_sku_id": "SKU-1001",
            "recommendation": "PRIORITIZE",
            "score_total": 80,
            "citation": CITATION,
        }],
        "metrics": [],
        "citations": [CITATION, MARKET_CITATION],
        "scope": {
            "tenant_id": "TNT-000001", "env_id": "ENV-000001",
            "warehouse_id": "WH-US-01", "sku_ids": [],
            "snapshot_id": "SNP-000001", "policy_version": "SELECTION-2027-01-v1",
            "as_of": "2026-12-28T12:00:00+08:00", "market_snapshot_id": MARKET_ID,
        },
        "evidence_bundle_artifact_id": "ART-1",
        "proposal_brief_artifact_id": "ART-2",
        "revision": 0,
        "revision_notes": [],
    }
    return report, bundle, proposal


def test_selection_artifacts_validate_and_hard_checks_pass():
    report, bundle, proposal = _sample()
    validate_artifact("EVIDENCE_BUNDLE", bundle)
    validate_artifact("PROPOSAL_BRIEF", proposal)
    validate_artifact("ANALYSIS_REPORT", report)
    hard = evaluate_hard_checks(report, bundle, proposal)
    assert hard == {"ok": True, "issues": []}


def test_selection_hard_checks_detect_mismatches_and_write_fields():
    mutations = []

    r, b, p = _sample()
    r["findings"][0]["score_total"] = 99
    mutations.append(("FINDINGS_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["findings"][0]["citation"] = "demo://unknown"
    mutations.append(("FINDING_CITATION_UNKNOWN", r, b, p))

    r, b, p = _sample()
    p["params"]["selection"]["market_snapshot_id"] = "MKT-OTHER"
    mutations.append(("MARKET_SNAPSHOT_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["scope"]["market_snapshot_id"] = "MKT-OTHER"
    mutations.append(("MARKET_SNAPSHOT_MISMATCH", r, b, p))

    r, b, p = _sample()
    b["items"][0]["payload"].pop("market_snapshot_id")
    mutations.append(("MARKET_SNAPSHOT_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["title"] = "WH-US-01 选品报告"
    mutations.append(("REPORT_TITLE_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["limitations"] = ["仅为演示。"]
    mutations.append(("SELECTION_LIMITATION_INCOMPLETE", r, b, p))

    r, b, p = _sample()
    p["params"]["selection"]["candidates"][0]["approval"] = "auto"
    mutations.append(("WRITE_IN_PROPOSAL", r, b, p))

    r, b, p = _sample()
    p["write_actions"] = ["change_price"]
    mutations.append(("WRITE_IN_PROPOSAL", r, b, p))

    r, b, p = _sample()
    r["scope"]["policy_version"] = "SELECTION-2027-01-v1"
    # sanity copy untouched
    assert copy.deepcopy(r)["scope"]["tenant_id"] == "TNT-000001"

    for expected_code, report, bundle, proposal in mutations:
        hard = evaluate_hard_checks(report, bundle, proposal)
        assert hard["ok"] is False, expected_code
        assert expected_code in {i["code"] for i in hard["issues"]}, (expected_code, hard)

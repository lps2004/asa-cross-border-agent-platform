# -*- coding: utf-8 -*-
"""M23 unit: competitor_diff artifact schemas and deterministic A08 hard checks."""
from __future__ import annotations

from app.agents.artifacts import validate_artifact
from app.agents.contracts import evaluate_hard_checks

MARKET_ID = "MKT-DEMO-2026-12-28-01"
CITATION = f"market:{MARKET_ID}:OFR-US-001"
MARKET_CITATION = f"market_snapshot:{MARKET_ID}:as_of"


def _sample() -> tuple[dict, dict, dict]:
    row = {
        "sku_id": "SKU-1001",
        "positioning": "PREMIUM",
        "price_gap_vs_lowest_bps": 1431,
        "suggestion_codes": ["CONFIRM_MATCH", "PRICE_REVIEW", "REVIEW_BENCHMARK"],
        "pending_match_count": 1,
    }
    proposal = {
        "action": "competitor_diff",
        "domain": "competitor_diff",
        "target": {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
        "params": {
            "competitor": {
                "snapshot_id": "SUPPLY-v1",
                "market_snapshot_id": MARKET_ID,
                "market_as_of": "2026-12-28T12:00:00+08:00",
                "window_days": 30,
                "policy_version": "COMPETITOR-2027-01-v1",
                "match_confidence_threshold": 0.75,
                "high_priority_suggestion_count": 2,
                "rows": [row],
                "pending_match_count": 1,
                "unmatched_offer_count": 2,
                "disclaimer": "演示合成市场快照与自有卖点档案（非真实抓取）；低置信度匹配需人工确认；只读建议不自动改价/上架/补货/审批/执行。",
            },
        },
        "calc_id": "CALC-M23-TEST",
        "policy_version": "COMPETITOR-2027-01-v1",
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
        "title": "WH-US-01 竞品差异与调整建议报告（演示市场快照）",
        "summary": "演示市场快照竞品差异与调整建议",
        "facts": ["SKU-1001 价格定位 PREMIUM，相对竞品最低价 1431 bps。"],
        "hypotheses": ["低置信度匹配经人工确认后可能改变结论。"],
        "limitations": [
            "演示合成市场快照与自有卖点档案，非真实抓取。",
            "毛利为商品成本估算，不等同贡献毛利；低置信度匹配需人工确认。",
            "只做竞品差异对比与调整建议，不自动改价、上架、下架、补货、审批或执行。",
        ],
        "findings": [{
            "sku_id": "SKU-1001",
            "positioning": "PREMIUM",
            "suggestion_codes": ["CONFIRM_MATCH", "PRICE_REVIEW", "REVIEW_BENCHMARK"],
            "citation": CITATION,
        }],
        "metrics": [],
        "citations": [CITATION, MARKET_CITATION],
        "scope": {
            "tenant_id": "TNT-000001", "env_id": "ENV-000001",
            "warehouse_id": "WH-US-01", "sku_ids": [],
            "snapshot_id": "SNP-000001", "policy_version": "COMPETITOR-2027-01-v1",
            "as_of": "2026-12-28T12:00:00+08:00", "market_snapshot_id": MARKET_ID,
        },
        "evidence_bundle_artifact_id": "ART-1",
        "proposal_brief_artifact_id": "ART-2",
        "revision": 0,
        "revision_notes": [],
    }
    return report, bundle, proposal


def test_competitor_artifacts_validate_and_hard_checks_pass():
    report, bundle, proposal = _sample()
    validate_artifact("EVIDENCE_BUNDLE", bundle)
    validate_artifact("PROPOSAL_BRIEF", proposal)
    validate_artifact("ANALYSIS_REPORT", report)
    hard = evaluate_hard_checks(report, bundle, proposal)
    assert hard == {"ok": True, "issues": []}


def test_competitor_hard_checks_detect_mismatches_limitations_and_write_fields():
    mutations = []

    r, b, p = _sample()
    r["findings"][0]["positioning"] = "VALUE"
    mutations.append(("FINDINGS_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["findings"][0]["suggestion_codes"] = ["PRICE_REVIEW"]
    mutations.append(("FINDINGS_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["findings"][0]["citation"] = "demo://unknown"
    mutations.append(("FINDING_CITATION_UNKNOWN", r, b, p))

    r, b, p = _sample()
    p["params"]["competitor"]["market_snapshot_id"] = "MKT-OTHER"
    mutations.append(("MARKET_SNAPSHOT_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["scope"]["market_snapshot_id"] = "MKT-OTHER"
    mutations.append(("MARKET_SNAPSHOT_MISMATCH", r, b, p))

    r, b, p = _sample()
    b["items"][0]["payload"].pop("market_snapshot_id")
    mutations.append(("MARKET_SNAPSHOT_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["title"] = "WH-US-01 竞品差异报告"
    mutations.append(("REPORT_TITLE_MISMATCH", r, b, p))

    r, b, p = _sample()
    r["limitations"] = ["仅为演示。"]
    mutations.append(("COMPETITOR_LIMITATION_INCOMPLETE", r, b, p))

    r, b, p = _sample()
    p["params"]["competitor"]["high_priority_suggestion_count"] = 99
    mutations.append(("PROPOSAL_INVALID", r, b, p))

    r, b, p = _sample()
    p["params"]["competitor"]["rows"][0]["approval"] = "auto"
    mutations.append(("WRITE_IN_PROPOSAL", r, b, p))

    r, b, p = _sample()
    p["write_actions"] = ["change_price"]
    mutations.append(("WRITE_IN_PROPOSAL", r, b, p))

    r, b, p = _sample()
    r["execution_id"] = "EXE-1"
    mutations.append(("WRITE_IN_PROPOSAL", r, b, p))

    for expected_code, report, bundle, proposal in mutations:
        hard = evaluate_hard_checks(report, bundle, proposal)
        assert hard["ok"] is False, expected_code
        assert expected_code in {i["code"] for i in hard["issues"]}, (expected_code, hard)

# -*- coding: utf-8 -*-
"""M3 unit: deterministic DAG builder/validator and typed artifact schemas."""
from __future__ import annotations

import copy

import pytest

from app.agents.artifacts import ARTIFACT_KINDS, validate_artifact
from app.agents.dag import ANALYSIS_BUDGET, build_dag, validate_dag
from app.domain.errors import AppError


def test_build_replenishment_dag_active_skipped_and_dependencies():
    dag = build_dag("REPLENISHMENT")
    assert dag["scene"] == "REPLENISHMENT"
    assert dag["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]
    assert dag["limits"]["max_parallel_domains"] == 2
    assert dag["limits"]["max_replans"] == 1
    assert dag["limits"]["max_revise"] == 1
    by_role = {n["role_code"]: n for n in dag["nodes"]}
    assert set(by_role) == {"A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08"}
    for role in ("A01", "A02", "A03", "A07", "A08"):
        assert by_role[role]["status"] == "PENDING"
        assert by_role[role]["skip_reason"] is None
    for role in ("A04", "A05", "A06"):
        assert by_role[role]["status"] == "SKIPPED"
        assert by_role[role]["skip_reason"] == "scene_not_selected"
        assert by_role[role]["depends_on"] == ["A01"]
    assert by_role["A01"]["depends_on"] == []
    assert by_role["A02"]["depends_on"] == ["A01"]
    assert by_role["A03"]["depends_on"] == ["A01"]
    assert by_role["A07"]["depends_on"] == ["A02", "A03"]
    assert by_role["A08"]["depends_on"] == ["A07"]
    for node in dag["nodes"]:
        assert node["agent_role"] in {
            "coordinator", "evidence", "replenishment", "fulfillment",
            "voc", "contribution", "synthesis", "review",
        }


def test_build_knowledge_dag_skips_replenishment_domain():
    dag = build_dag("KNOWLEDGE")
    assert dag["active_roles"] == ["A01", "A02", "A07", "A08"]
    by_role = {n["role_code"]: n for n in dag["nodes"]}
    assert by_role["A03"]["status"] == "SKIPPED"
    assert by_role["A07"]["depends_on"] == ["A02"]


@pytest.mark.parametrize("mutate", [
    lambda d: d["nodes"][0]["depends_on"].append("A08"),        # cycle
    lambda d: d["nodes"].pop(),                                  # missing review role
    lambda d: d["nodes"].append(copy.deepcopy(d["nodes"][0])),   # duplicate role
    lambda d: d["nodes"][2].update(status="SKIPPED"),            # active role skipped / reason mismatch
    lambda d: d["nodes"][3].update(skip_reason=None),            # SKIPPED without reason
    lambda d: d["nodes"][1].update(depends_on=["A99"]),          # unknown dependency
    lambda d: d["nodes"][1].update(depends_on=["A02"]),          # self dependency
    lambda d: (d["nodes"][3].update(status="PENDING", skip_reason=None),
               d["nodes"][4].update(status="PENDING", skip_reason=None)),  # >2 active domain roles
    lambda d: d.update(scene="OTHER"),                           # unsupported scene
    lambda d: d.update(plan_version=0),
])
def test_validate_dag_rejects_invalid_graphs(mutate):
    dag = build_dag("REPLENISHMENT")
    mutate(dag)
    with pytest.raises(AppError) as excinfo:
        validate_dag(dag)
    assert excinfo.value.code.value == "PLAN_INVALID"


def test_build_dag_rejects_unknown_scene():
    with pytest.raises(AppError) as excinfo:
        build_dag("UNKNOWN")
    assert excinfo.value.code.value == "PLAN_INVALID"


def _valid_payloads() -> dict[str, dict]:
    report_finding = {
        "sku_id": "SKU-1001", "classification": "STOCKOUT_RISK", "suggested_qty": 30,
        "transport": "air", "est_cost_cents": 36000, "citation": "sku:SKU-1001:classification",
    }
    return {
        "EVIDENCE_BUNDLE": {
            "items": [{
                "type": "METRIC", "source_id": "snapshot:SNP-000001", "source_version": "v1",
                "citation": "snapshot:SNP-000001:supply", "summary": "快照读取成功", "payload": {},
            }],
            "gaps": [],
            "quality": {"snapshot_id": "SNP-000001", "snapshot_hash": "b" * 64, "status": "READY"},
        },
        "PROPOSAL_BRIEF": {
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
        },
        "ANALYSIS_REPORT": {
            "title": "WH-US-01 补货分析报告", "summary": "共 1 个 SKU 建议补货。",
            "facts": ["SKU-1001 建议补货 30 件。"], "hypotheses": ["假设不变时有效。"],
            "limitations": ["仅基于固定快照。"], "findings": [report_finding],
            "metrics": [{
                "metric_key": "inventory_available_total", "value": "480.000000",
                "unit": "qty", "citation": "sql:lineage:inventory_available_total",
            }],
            "citations": ["sku:SKU-1001:classification", "sql:lineage:inventory_available_total"],
            "scope": {
                "tenant_id": "TNT-000001", "env_id": "ENV-000001", "warehouse_id": "WH-US-01",
                "sku_ids": [], "snapshot_id": "SNP-000001", "policy_version": "SP-2026-12-v1",
                "as_of": "2026-12-28T12:00:00+08:00",
            },
            "evidence_bundle_artifact_id": "ART-EV", "proposal_brief_artifact_id": "ART-PR",
            "revision": 0, "revision_notes": [],
        },
        "EXECUTION_RESULT": {
            "status": "SUCCEEDED", "change_id": "CHG-1", "execution_id": "EXE-1",
            "receipt": {"ok": True}, "verify_summary": ["VERIFY_OK"],
        },
        "REVIEW_VERDICT": {
            "verdict": "PASS", "issues": [], "hard_checks": {"ok": True, "issues": []},
            "reviewed_artifact_id": "ART-RPT",
        },
        "ANALYSIS_DETAIL": {
            "scene": "PRODUCT_SELECTION", "warehouse_id": "WH-US-01",
            "market_snapshot_id": "MKT-DEMO-2026-12-28-01",
            "market_as_of": "2026-12-28T12:00:00+08:00", "window_days": 30,
            "policy_version": "SELECTION-2027-01-v1", "candidates": [],
            "citations": ["market_snapshot:MKT-DEMO-2026-12-28-01:as_of"],
        },
        "AGENT_INSIGHT": {
            "schema_version": 1,
            "scene": "PRODUCT_SELECTION",
            "domain": "product_selection",
            "role_code": "A03",
            "headline": "选品候选专域洞察（只读）",
            "key_points": [{
                "text": "规则档位给出候选建议，需由业务人员人工复核。",
                "evidence_refs": ["market_snapshot:MKT-DEMO-2026-12-28-01:as_of"],
            }],
            "risks": [],
            "recommendations": [],
            "evidence_refs": ["market_snapshot:MKT-DEMO-2026-12-28-01:as_of"],
            "degraded": False,
            "degraded_reason": None,
            "model": {
                "purpose": "a03_domain_insight", "mode": "live", "model": "nvidia/test-model",
            },
        },
    }


def test_all_artifact_kinds_validate():
    payloads = _valid_payloads()
    assert set(payloads) == set(ARTIFACT_KINDS)
    for kind, payload in payloads.items():
        assert validate_artifact(kind, payload) is payload


@pytest.mark.parametrize("kind,mutate", [
    ("EVIDENCE_BUNDLE", lambda p: p["quality"].update(status="BUILDING")),
    ("EVIDENCE_BUNDLE", lambda p: p["items"][0].update(type="UNKNOWN")),
    ("PROPOSAL_BRIEF", lambda p: p["params"]["suggestions"][0].update(suggested_qty=0)),
    ("PROPOSAL_BRIEF", lambda p: p["params"]["suggestions"][0].update(transport="drone")),
    ("ANALYSIS_REPORT", lambda p: p.update(citations=[])),
    ("ANALYSIS_REPORT", lambda p: p.update(limitations=[])),
    ("ANALYSIS_REPORT", lambda p: p["scope"].pop("snapshot_id")),
    ("ANALYSIS_REPORT", lambda p: p.update(revision=2)),
    ("EXECUTION_RESULT", lambda p: p.update(status="DONE")),
    ("REVIEW_VERDICT", lambda p: p.update(verdict="MAYBE")),
    ("REVIEW_VERDICT", lambda p: p.update(extra=True)),
])
def test_invalid_artifact_payloads_raise(kind, mutate):
    payload = copy.deepcopy(_valid_payloads()[kind])
    mutate(payload)
    with pytest.raises(AppError) as excinfo:
        validate_artifact(kind, payload)
    assert excinfo.value.code.value == "ARTIFACT_INVALID"


def test_unknown_artifact_kind_rejected():
    with pytest.raises(AppError) as excinfo:
        validate_artifact("UNKNOWN_KIND", {})
    assert excinfo.value.code.value == "ARTIFACT_INVALID"
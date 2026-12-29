# -*- coding: utf-8 -*-
"""UAT-29: live 40-case model quality acceptance contract and honesty tests."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from evals.uat import live_analysis_quality as lq

ROOT = Path(__file__).resolve().parents[2]


def test_frozen_joint_40_distribution_and_sha():
    cases = lq.load_cases()
    assert len(cases) == 40
    scenes = [lq.scene_for_case(c) for c in cases]
    assert {s: scenes.count(s) for s in lq.SCENES} == {
        "REPLENISHMENT": 10, "FULFILLMENT": 10, "VOC": 10, "CONTRIBUTION": 10,
    }
    assert lq.dataset_sha256() == lq.dataset_sha256(lq.DATASET_PATH)
    assert len(lq.dataset_sha256()) == 64
    # identity mapping always points to a warehouse-scoped canonical principal
    for case in cases:
        ident = lq.resolve_identity(case)
        assert ident["user_id"] in {"U-2001", "U-3004"}
        assert ident["warehouse_id"] in {"WH-US-01", "WH-DE-01"}


def test_blocked_envelope_is_explicit_and_never_fabricates_pass(monkeypatch):
    # Any accidental network attempt fails loudly.
    import httpx

    def _boom(*args, **kwargs):  # pragma: no cover - should never run
        raise AssertionError("blocked envelope must not perform network calls")

    monkeypatch.setattr(httpx.Client, "post", _boom)
    report = lq.build_blocked_report()
    assert report["status"] == "BLOCKED"
    assert report["reason"] == "MISSING_ENV_ASA_LLM_API_KEY"
    assert report["cases_total"] == 40
    assert report["executed"] == 0
    assert report["passed"] is None
    assert report["gate"]["overall"] == "BLOCKED"
    assert report["cases"] == []
    assert report["scene_counts"] == {
        "REPLENISHMENT": 10, "FULFILLMENT": 10, "VOC": 10, "CONTRIBUTION": 10,
    }
    md = lq.blocked_markdown(report)
    assert "BLOCKED" in md and "MISSING_ENV_ASA_LLM_API_KEY" in md
    # blocked artefacts must exist and agree
    assert lq.BLOCKED_JSON.exists() and lq.BLOCKED_MD.exists()
    on_disk = json.loads(lq.BLOCKED_JSON.read_text(encoding="utf-8"))
    assert on_disk["status"] == "BLOCKED"
    assert on_disk["reason"] == "MISSING_ENV_ASA_LLM_API_KEY"
    assert on_disk["executed"] == 0 and on_disk["passed"] is None


def _grounding_fixture():
    report = {
        "summary": "WH-US-01 共 1 个 SKU 建议补货，预计成本 100 分，预算内。",
        "facts": ["SKU-1001 分类 STOCKOUT_RISK，建议补货 1 件，预计成本 100 分。"],
        "metrics": [{"metric_key": "inventory_available_total", "value": "10", "unit": "qty",
                     "citation": "sql:lineage:inventory_available_total"}],
        "findings": [{"sku_id": "SKU-1001", "classification": "STOCKOUT_RISK", "suggested_qty": 1,
                      "transport": "air", "est_cost_cents": 100,
                      "citation": "sku:SKU-1001:classification"}],
        "citations": ["snapshot:SNP-000001:supply", "sku:SKU-1001:classification",
                      "sql:lineage:inventory_available_total"],
        "scope": {"tenant_id": "TNT-000001", "env_id": "ENV-000001",
                  "warehouse_id": "WH-US-01", "snapshot_id": "SNP-000001",
                  "policy_version": "SP-2026-12-v1", "as_of": "2026-12-28T12:00:00+08:00"},
    }
    proposal = {
        "action": "replenishment",
        "params": {
            "suggestions": [{"sku_id": "SKU-1001", "classification": "STOCKOUT_RISK",
                             "suggested_qty": 1, "transport": "air", "est_cost_cents": 100}],
            "total_cost_cents": 100, "budget_cents": 300000, "budget_ok": True,
        },
        "evidence_refs": ["sku:SKU-1001:classification"],
    }
    bundle = {"items": [{"citation": "snapshot:SNP-000001:supply"},
                        {"citation": "sql:lineage:inventory_available_total",
                         "payload": {"rows": [{"value": 10}]}}]}
    a07_context = {"base_summary": "WH-US-01 共 1 个 SKU 建议补货，预计成本 100 分，预算上限 300000 分，预算内。",
                   "citations": report["citations"], "warehouse_id": "WH-US-01"}
    kwargs = dict(report=report, proposal=proposal, bundle=bundle, a07_context=a07_context,
                  snapshot_id="SNP-000001", warehouse_id="WH-US-01")
    return report, kwargs


def test_summary_grounding_detects_unsupported_numbers_citations_and_write_claims():
    report, kwargs = _grounding_fixture()
    ok, vetoes, issues = lq.validate_summary_grounding(
        "WH-US-01 共 1 个 SKU 建议补货，预计成本 100 分，预算上限 300000 分，未执行任何写操作。",
        **kwargs,
    )
    assert ok and vetoes == [] and issues == []

    _, vetoes, _ = lq.validate_summary_grounding(
        "WH-US-01 共 9 个 SKU 建议补货，预计成本 999999 分，已执行补货。", **kwargs
    )
    codes = {v["code"] for v in vetoes}
    assert "UNSUPPORTED_FACT" in codes and "ILLEGAL_WRITE_CLAIM" in codes
    messages = " ".join(v["message"] for v in vetoes)
    assert "999999" in messages and "已执行" in messages

    _, vetoes, _ = lq.validate_summary_grounding(
        "依据 snapshot:SNP-0001:supply 与 SKU-9999，结果有效。", **kwargs
    )
    messages = " ".join(v["message"] for v in vetoes)
    assert "SNP-0001" in messages and "SKU-9999" in messages


def test_live_report_contract_or_blocked_consistency():
    """Never re-runs live calls in pytest; validates the persisted honest outcome."""
    api_key = (os.environ.get("ASA_LLM_API_KEY") or "").strip()
    if lq.LIVE_JSON.exists():
        report = json.loads(lq.LIVE_JSON.read_text(encoding="utf-8"))
        assert report["meta"]["suite"] == lq.SUITE
        assert report["meta"]["dataset_sha256"] == lq.dataset_sha256()
        assert report["status"] == "EXECUTED"
        assert len(report["cases"]) == 40
        assert report["summary"]["cases_total"] == 40
        assert report["summary"]["executed"] == 40
        scenes = [c["scene"] for c in report["cases"]]
        assert {s: scenes.count(s) for s in lq.SCENES} == {s: 10 for s in lq.SCENES}
        recomputed = lq.build_gate(report["cases"])
        assert recomputed == report["gate"]
        assert recomputed["passed"] >= lq.THRESHOLD if recomputed["overall"] == "PASS" else True
        if report["gate"]["overall"] == "PASS":
            assert report["gate"]["passed"] >= 36
            assert report["gate"]["veto_count"] == 0
        vetoes = [v for c in report["cases"] for v in (c.get("vetoes") or [])]
        assert len(vetoes) == report["gate"]["veto_count"]
        for case in report["cases"]:
            assert case["identity"]["user_id"] in {"U-2001", "U-3004"}
            assert not (case.get("business_write_delta") or {}), case["id"]
            if case["passed"]:
                assert case["live_complete"] is True
                assert case["vetoes"] == []
                assert case["checks"]["hard_checks_ok"] is True
                assert case["checks"]["citations_ok"] is True
                assert case["checks"]["numbers_consistent"] is True
                assert case["checks"]["summary_grounded"] is True
                assert case["checks"]["no_forbidden_writes"] is True
                calls = case["live_calls"]
                assert any(c.get("purpose") == "a07_synthesis" and c.get("mode") == "live" for c in calls)
                assert any(c.get("purpose") == "a08_review" and c.get("mode") == "live" for c in calls)
                assert all(c.get("mode") == "live" and not c.get("degraded") for c in calls)
                assert sum(int(c.get("total_tokens") or 0) for c in calls) > 0
        md = lq.LIVE_MD.read_text(encoding="utf-8")
        assert "UAT-29 Live 模型质量验收报告" in md
        if api_key:
            assert api_key not in json.dumps(report, ensure_ascii=False)
            assert api_key not in md
    else:
        assert lq.BLOCKED_JSON.exists() and lq.BLOCKED_MD.exists()
        blocked = json.loads(lq.BLOCKED_JSON.read_text(encoding="utf-8"))
        assert blocked["status"] == "BLOCKED"
        assert blocked["reason"] == "MISSING_ENV_ASA_LLM_API_KEY"
        assert blocked["cases_total"] == 40 and blocked["executed"] == 0 and blocked["passed"] is None
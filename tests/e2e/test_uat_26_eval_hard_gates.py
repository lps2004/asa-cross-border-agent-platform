# -*- coding: utf-8 -*-
"""UAT-26: eval report hard gates + canonical numeric/citation validity 100% + VOC topic macro-F1."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.uat_audit import build_uat_26_report

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "evals" / "reports" / "uat_26_numeric_citations_v1.json"
TOPIC_REPORT = ROOT / "evals" / "reports" / "uat_26_topic_f1.json"


@pytest.fixture(autouse=True)
def _canonical_uat26_env(topology):
    """Make UAT-26 self-contained inside the full pytest run: canonical fixtures + M3 seed + graph projection."""
    from evals.graph_runner import prepare_graph_environment
    from scripts import seed_fixtures
    from scripts._env import load_env

    load_env()
    seed_fixtures.seed_target("test", topology)
    prepare_graph_environment("asa_intel_test")
    yield


def test_uat_26_eval_hard_gates_numeric_and_citations():
    report = build_uat_26_report(database="asa_intel_test")
    assert report["ok"] is True, report["gate"]
    assert report["gate"]["overall"] == "PASS"
    assert report["hard_gates_all_zero"] is True, report["hard_gates"]
    assert all(v == 0 for v in report["hard_gates"].values())
    assert report["audit"]["ok"] is True, report["audit"]["failed_checks"]
    assert report["audit"]["hard_gates_all_zero"] is True

    canonical = report["canonical_checks"]
    expected_ids = {
        "supply_rule_canonical", "analysis_fulfillment_canonical", "analysis_voc_canonical",
        "analysis_contribution_canonical", "nl2sql_inventory_available_total",
        "graph_sku1001_suppliers", "execution_receipt_canonical",
    }
    assert {r["id"] for r in canonical["results"]} == expected_ids
    assert canonical["total"] == 7 and canonical["passed"] == 7 and canonical["failed"] == 0
    assert canonical["pass_rate"] == 1.0 and canonical["all_passed"] is True
    assert all(r["passed"] and r["citations_resolvable"] for r in canonical["results"])

    # Honest scope: frozen M6 analysis gold 18/85 is retained, never re-labelled 100%.
    gold = report["audit"]["analysis_frozen_gold"]
    assert gold == {"rule": {"passed": 18, "executed": 85}, "scripted": {"passed": 18, "executed": 85}}
    assert any("18/85" in n and "NOT claimed as 100%" in n for n in report["audit"]["notes"])

    # Committed report must exist and agree on gate + canonical check ids/results.
    committed = json.loads(REPORT.read_text(encoding="utf-8"))
    assert committed["ok"] is True and committed["gate"]["overall"] == "PASS"
    assert committed["canonical_checks"]["passed"] == 7
    assert committed["canonical_checks"]["total"] == 7
    assert committed["hard_gates_all_zero"] is True
    assert {r["id"] for r in committed["canonical_checks"]["results"]} == expected_ids
    assert committed["audit"]["analysis_frozen_gold"] == gold

    # UAT-26 also requires independent VOC topic classification macro-F1 >= 0.85.
    topic = json.loads(TOPIC_REPORT.read_text(encoding="utf-8"))
    assert topic["gate"] == "PASS" and topic["test_metrics"]["macro_f1"] >= 0.85, topic.get("test_metrics")
    assert topic["dataset"]["total"] == 60 and topic["dataset"]["classes"] == 5
    assert topic["annotation_disclosure"]["single_annotator_in_project"] is True
    assert topic["annotation"]["evidence_per_case"] is True
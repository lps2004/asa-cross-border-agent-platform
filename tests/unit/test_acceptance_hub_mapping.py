# -*- coding: utf-8 -*-
"""M9 acceptance traceability: HUB-001..044 matrix and full-400 honest summary."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def test_hub_mapping_covers_all_44_with_real_paths_and_uat_refs():
    doc = _load("acceptance/hub_mapping.json")
    assert doc["version"] == "v0.3-m9-hub" and doc["total"] == 44 and len(doc["hubs"]) == 44
    assert [h["hub_id"] for h in doc["hubs"]] == [f"HUB-{i:03d}" for i in range(1, 45)]
    uat = _load("acceptance/uat_mapping.json")
    uat_ids = {u["uat_id"] for u in uat["uats"]}
    uat_status = {u["uat_id"]: u["status"] for u in uat["uats"]}
    for h in doc["hubs"]:
        assert h["requirement"], h["hub_id"]
        assert h["implementation_paths"] and h["tests"] and h["uat_ids"] and h["evidence"], h["hub_id"]
        for path in h["implementation_paths"] + h["tests"]:
            assert (ROOT / path).is_file(), (h["hub_id"], path)
        for uid in h["uat_ids"]:
            assert uid in uat_ids, (h["hub_id"], uid)
        for ev in h["evidence"]:
            assert (ROOT / ev).is_file(), (h["hub_id"], ev)
        if all(uat_status[uid] == "PASSED" for uid in h["uat_ids"]):
            assert h["status"] == "PASSED", h["hub_id"]
        else:
            assert h["status"] == "IN_PROGRESS", h["hub_id"]


def test_full_400_summary_is_honest_about_coverage_vs_gold_pass_rate():
    doc = _load("evals/reports/full_400_v1.json")
    assert doc["gate"]["overall"] == "PASS"
    s = doc["summary"]
    assert s["dataset_total"] == 400 and s["rule_scripted_coverage"]["executed"] == 400
    assert s["rule_scripted_coverage"]["gold_passed_display_only"] == 319
    assert s["rule_scripted_coverage"]["gold_failed_display_only"] == 81
    assert s["analysis"]["coverage_executed"] == 100
    assert s["analysis"]["historical_gold_passed_display_only"] == 19
    assert s["analysis"]["historical_gold_failed_display_only"] == 81
    assert s["execution"]["rule"]["passed"] == 300 and s["execution"]["scripted"]["passed"] == 300
    assert s["execution"]["live"]["status"] == "BLOCKED"
    assert s["hard_gates_all_zero"] is True
    assert s["additional"]["m7_multiagent"]["passed"] == 20
    assert s["additional"]["m7_multiagent"]["faults_passed"] == 6
    assert s["additional"]["graph_uat20"]["passed"] == 20
    assert s["additional"]["graph_attacks10"]["all_rejected"] is True
    assert s["additional"]["uat_26"]["topic_macro_f1"] >= 0.85
    live_path = ROOT / "evals/reports/uat_29_live_v1.json"
    if live_path.is_file():
        live = json.loads(live_path.read_text(encoding="utf-8"))
        assert s["live_analysis_uat29"]["status"] == "EXECUTED"
        assert s["live_analysis_uat29"]["passed"] == live["gate"]["passed"]
        assert s["live_analysis_uat29"]["veto_count"] == live["gate"]["veto_count"]
    else:
        assert s["live_analysis_uat29"]["status"] == "BLOCKED"
        assert s["live_analysis_uat29"]["passed"] is None
    assert (ROOT / "evals/reports/full_400_v1.md").is_file()
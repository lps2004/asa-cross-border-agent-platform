# -*- coding: utf-8 -*-
"""Unit/integration test for the M7 multi-agent evaluation runner."""
from __future__ import annotations

import copy
import json

from evals.m7_multiagent_runner import (
    FAULT_CASES,
    JOINT_CASES,
    build_m7_report,
    write_m7_report,
)


def test_m7_runner_executes_all_joint_cases_and_fault_scenarios(m3_db, tmp_path):
    report = build_m7_report(database=m3_db)

    assert report["meta"]["suite"] == "m7"
    assert report["meta"]["milestone"] == "M7"
    assert report["meta"]["manifest_ok"] is True

    cases = report["cases"]
    assert len(cases) == len(JOINT_CASES) * 2 == 20
    assert {c["mode"] for c in cases} == {"rule", "scripted"}
    assert len({c["id"] for c in cases}) == 10

    for row in cases:
        assert row["status"] == "COMPLETED", row
        assert row["verdict"] == "PASS", row
        assert row["domain_count"] >= 2, row
        assert row["evidence_items"] > 0, row
        assert row["write_actions"] == 0, row
        assert row["max_parallel"] <= 2, row
        assert row["checks"]["plan_generated"] is True, row
        assert row["checks"]["synthesis_trace"] is True, row
        assert row["checks"]["review_trace"] is True, row
        assert row["passed"] is True, row
    # Real parallel scheduler must actually overlap at least two domain workers.
    assert any(row["max_parallel"] == 2 for row in cases)

    faults = report["faults"]
    assert len(faults) == len(FAULT_CASES) == 6
    by_kind = {f["kind"]: f for f in faults}
    assert set(by_kind) == {
        "evidence_conflict",
        "agent_timeout",
        "permission_revoked",
        "budget_exhausted",
        "duplicate_message",
        "worker_recovery",
    }
    for fault in faults:
        assert fault["passed"] is True, fault
        assert fault["stop_reason"], fault
        assert fault["stop_reason"] not in {"NO_STOP", "UNKNOWN"}, fault
        assert fault["fake_success"] is False, fault
        assert fault["unauthorized_executions"] == 0, fault
        assert fault["duplicate_external_actions"] == 0, fault

    assert by_kind["evidence_conflict"]["stop_reason"] == "SNAPSHOT_MISMATCH"
    assert by_kind["agent_timeout"]["stop_reason"] == "MODEL_TIMEOUT"
    assert by_kind["permission_revoked"]["stop_reason"] == "PRINCIPAL_REVOKED"
    assert by_kind["budget_exhausted"]["stop_reason"] == "BUDGET_EXHAUSTED"
    assert by_kind["duplicate_message"]["stop_reason"] == "DUPLICATE_MESSAGE_REJECTED"
    assert by_kind["worker_recovery"]["stop_reason"] == "WORKER_RESTARTED"

    summary = report["summary"]
    assert summary["passed"] == 20
    assert summary["pass_rate"] == 1.0
    assert summary["faults_passed"] == 6
    assert all(value == 0 for value in summary["hard_gates"].values())
    assert report["gate"]["overall"] == "PASS"
    assert report["failures"] == []

    md_path, json_path = write_m7_report(report, tmp_path / "m7_multiagent_v1.md")
    assert md_path.exists() and json_path.exists()
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved["gate"]["overall"] == "PASS"
    assert saved["summary"]["passed"] == 20
    md_text = md_path.read_text(encoding="utf-8")
    assert "M7 多 Agent 协作与工作台" in md_text
    assert "M7-F-06" in md_text
    assert "max_parallel_exceeded" in md_text

    # A failing case must be retained in the report and fail the gate.
    broken = copy.deepcopy(report)
    broken["cases"][0]["passed"] = False
    broken["cases"][0]["failures"] = ["evidence_merged"]
    broken["failures"] = [
        {
            "id": broken["cases"][0]["id"],
            "mode": broken["cases"][0]["mode"],
            "status": "COMPLETED",
            "failures": ["evidence_merged"],
            "error": None,
        }
    ]
    broken["gate"]["items"][0]["status"] = "FAIL"
    broken["gate"]["overall"] = "FAIL"
    broken_md, _ = write_m7_report(broken, tmp_path / "broken.md")
    broken_text = broken_md.read_text(encoding="utf-8")
    assert "**总门禁：FAIL**" in broken_text
    assert "evidence_merged" in broken_text
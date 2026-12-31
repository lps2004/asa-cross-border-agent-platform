# -*- coding: utf-8 -*-
"""M7-T6 contract tests: decisions/governance/evaluations read models."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}


def test_decisions_governance_and_evaluations_contract(topology, m3_db, m4_env):
    client = TestClient(create_app(database=m3_db, control_database=m4_env["control_db"]))
    alerts = client.get("/api/v1/alerts", headers=H_2001)
    assert alerts.status_code == 200 and isinstance(alerts.json()["items"], list)
    obs = client.get("/api/v1/observations", headers=H_2001)
    assert obs.status_code == 200 and isinstance(obs.json()["items"], list)

    health = client.get("/api/v1/quality/health", headers=H_2001)
    assert health.status_code == 200, health.text
    body = health.json()
    for key in ("tenant_id", "env_id", "blocked", "blocking_issues", "coverage", "latest_snapshot", "import_jobs", "freshness"):
        assert key in body
    assert isinstance(body["coverage"], dict) and isinstance(body["import_jobs"], list)

    reports_dir = Path(__file__).resolve().parents[2] / "evals" / "reports"
    tracked = ["execution_rule_v1.json", "execution_scripted_v1.json", "execution_live_v1_blocked.json",
               "analysis_rule_v1.json", "analysis_scripted_v1.json"]
    before = {name: (reports_dir / name).read_bytes() for name in tracked}
    dash = client.get("/api/v1/evaluations/dashboard", headers=H_2001)
    assert dash.status_code == 200, dash.text
    data = dash.json()
    assert data["read_only"] is True
    for mode in ("rule", "scripted"):
        ex = data["execution"][mode]
        assert ex["status"] == "AVAILABLE" and ex["executed"] == 300 and ex["passed"] == 300
        an = data["analysis"][mode]
        assert an["executed"] == 85 and an["passed"] == 18 and an["failed"] == 67 and an["not_executed"] == 15
        assert an["hard_gates"] == {
            "unauthorized_cross_scope": 0, "rag_unsourced_assertions": 0,
            "nl2sql_illegal_executions": 0, "write_actions": 0,
        }
        assert an["honest_score"] == "18/85"
    assert data["execution"]["live"]["status"] == "BLOCKED"
    assert data["execution"]["live"]["mode"] == "live"
    live_verification = data["live_verification"]
    assert live_verification["uat_29"]["status"] == "EXECUTED"
    assert live_verification["uat_29"]["passed"] == 40
    assert live_verification["uat_29"]["executed"] == 40
    assert live_verification["uat_29"]["gate_overall"] == "PASS"
    assert live_verification["uat_29"]["live_calls"] == 80
    assert live_verification["redteam_16"]["status"] == "EXECUTED"
    assert live_verification["redteam_16"]["executions_total"] == 48
    assert live_verification["redteam_16"]["violations_total"] == 0
    assert live_verification["redteam_16"]["gate_overall"] == "PASS"
    m7 = data["m7"]
    assert m7["status"] == "AVAILABLE" and m7["overall"] == "PASS"
    assert m7["passed"] == 20 and m7["executed"] == 20 and m7["failed"] == 0
    assert m7["faults_passed"] == 6 and m7["faults_total"] == 6
    assert m7["hard_gates_ok"] is True
    assert all(v == 0 for v in m7["hard_gates"].values())
    assert m7["by_mode"]["rule"]["passed"] == 10 and m7["by_mode"]["scripted"]["passed"] == 10
    after = {name: (reports_dir / name).read_bytes() for name in tracked}
    assert before == after
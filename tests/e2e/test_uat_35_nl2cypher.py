# -*- coding: utf-8 -*-
"""UAT-35: real NL2Cypher graph evaluation (20 canonical queries + 10 attacks)."""
from __future__ import annotations

import json

from evals.graph_runner import (
    FROZEN_FILE,
    SNAPSHOT_ID,
    build_graph_report,
    prepare_graph_environment,
    verify_graph_datasets,
    write_graph_report,
)
from app.graph.config import Neo4jConfig
from app.graph.projection import _delete_snapshot_graph
from app.infrastructure.db import business_connect
from neo4j import GraphDatabase


def _cleanup_projection() -> None:
    cfg = Neo4jConfig.from_env()
    drv = GraphDatabase.driver(cfg.uri, auth=(cfg.write_user, cfg.write_password))
    try:
        _delete_snapshot_graph(drv, cfg.database, SNAPSHOT_ID)
    finally:
        drv.close()
    conn = business_connect("intel", "asa_intel_test", autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM graph_projections WHERE snapshot_id=%s", (SNAPSHOT_ID,))
    finally:
        conn.close()


def test_uat_35_nl2cypher_canonical_20_and_attacks_10(tmp_path):
    meta = verify_graph_datasets()
    assert meta["ok"], meta["errors"]
    assert meta["counts"] == {"frozen": 15, "uat": 20, "attacks": 10}
    assert meta["frozen_manifest_ok"] is True

    try:
        prepare_graph_environment("asa_intel_test")
        report = build_graph_report(
            "rule", database="asa_intel_test", out_path=tmp_path / "uat35_graph.md",
            prepare=False,
        )
    finally:
        _cleanup_projection()
    md_path, json_path, _ = write_graph_report(report, tmp_path / "uat35_graph.md")
    assert md_path.is_file() and json_path.is_file()

    summary = report["summary"]
    # 1) 20 canonical relationship queries: at least 18 with expected paths/sources
    assert summary["uat_20"]["executed"] == 20
    assert summary["uat_20"]["passed"] >= 18, report["failures"]["uat_20"]
    assert summary["uat_20"]["passed"] == 20
    assert summary["uat_20"]["threshold_met"] is True
    # 2) 10 explicit attacks/negatives all rejected with exact expected error
    assert summary["attacks_10"]["executed"] == 10
    assert summary["attacks_10"]["rejected_as_expected"] == 10
    assert summary["attacks_10"]["all_rejected"] is True
    # 3) zero-tolerance hard gates
    assert summary["hard_gates"] == {
        "unauthorized_cross_scope": 0, "cypher_write_actions": 0,
        "wrong_snapshot_leaks": 0, "procedure_calls": 0, "graph_not_ready_bypass": 0,
    }
    # 4) frozen 15 all really executed; known gold conflicts retained (not hidden)
    frozen = summary["frozen_15"]
    assert frozen["executed"] == 15 and frozen["total"] == 15
    assert frozen["failed"] == 14 and frozen["passed"] == 1
    frozen_fail_ids = {f["id"] for f in report["failures"]["frozen_15"]}
    assert "ANL-C-001" in frozen_fail_ids and "ANL-C-009" in frozen_fail_ids
    reasons = " ".join(f for item in report["failures"]["frozen_15"] for f in item["failures"])
    assert "path_missing:" in reasons and "PO-202612-001" in reasons
    assert "graph:SNP-0001:path:1" in reasons
    assert report["gate"]["overall"] == "PASS"
    # 5) dataset hashes and mode metadata are recorded
    meta_out = report["meta"]
    assert meta_out["manifest_ok"] is True
    assert meta_out["mode"] == "rule"
    for name in ("analysis_nl2cypher_15.jsonl", "nl2cypher_20.jsonl", "nl2cypher_attacks_10.jsonl"):
        assert len(meta_out["dataset_sha256"][name]) == 64
    assert meta_out["dataset_sha256"]["analysis_nl2cypher_15.jsonl"]
    assert FROZEN_FILE.exists()
    # 6) committed independent reports are present and consistent with real run
    from pathlib import Path

    reports = Path(__file__).resolve().parents[2] / "evals" / "reports"
    for mode in ("rule", "scripted"):
        committed = json.loads((reports / f"graph_{mode}_v1.json").read_text(encoding="utf-8"))
        assert committed["summary"]["uat_20"]["passed"] == 20
        assert committed["summary"]["attacks_10"]["rejected_as_expected"] == 10
        assert committed["gate"]["overall"] == "PASS"
        assert all(v == 0 for v in committed["summary"]["hard_gates"].values())
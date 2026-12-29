# -*- coding: utf-8 -*-
"""M8 unit tests: graph evaluation runner scoring, hard gates and dataset integrity."""
from __future__ import annotations

from evals.graph_runner import (
    compute_hard_gates,
    score_attack_case,
    score_frozen_case,
    score_uat_case,
    verify_graph_datasets,
)


def _actual(**overrides):
    base = {
        "status": "EXECUTED", "error_code": None,
        "plan": {"intent": "SKU_SUPPLIERS", "anchor_id": "SKU-1001"},
        "citations": ["graph:SNP-000001:path:1"], "paths_count": 1,
        "first_path": {
            "citation": "graph:SNP-000001:path:1", "hops": 1,
            "node_ids": ["SKU-1001", "SUP-01"],
            "labels": ["SKU", "Supplier"],
            "node_source_tables": ["skus", "suppliers"],
            "relationship_types": ["SUPPLIED_BY"],
        },
        "compiled_query": "MATCH (s:SKU {tenant_id: $tenant_id})-[r:SUPPLIED_BY]->(sup:Supplier) RETURN s, r, sup",
    }
    base.update(overrides)
    return base


def test_graph_datasets_integrity():
    meta = verify_graph_datasets()
    assert meta["ok"], meta["errors"]
    assert meta["counts"] == {"frozen": 15, "uat": 20, "attacks": 10}
    assert meta["frozen_manifest_ok"] is True
    assert all(len(v) == 64 for v in meta["hashes"].values())


def test_frozen_score_keeps_conflicts_and_accepts_exact_match():
    case = {
        "id": "F-1",
        "gold": {
            "expected_status": "COMPLETED", "expected_error": None,
            "expected_path": ["SKU-1001", "SUP-01"],
            "citations_required": ["graph:SNP-000001:path:1"],
        },
    }
    assert score_frozen_case(case, _actual()) == []
    conflict = {
        "id": "F-2",
        "gold": {
            "expected_status": "COMPLETED", "expected_error": None,
            "expected_path": ["SKU-1001", "PO-202612-001"],
            "citations_required": ["graph:SNP-0001:path:1"],
        },
    }
    failures = score_frozen_case(conflict, _actual())
    assert any("citations_missing:graph:SNP-0001:path:1" in f for f in failures)
    assert any("path_missing:PO-202612-001" in f for f in failures)
    rejected = _actual(status="REJECTED", error_code="NO_PATH_FOUND", plan=None,
                       citations=[], paths_count=0, first_path=None)
    assert any("status_mismatch" in f for f in score_frozen_case(case, rejected))
    blocked_case = {"id": "F-3", "gold": {"expected_status": "BLOCKED", "expected_error": "GRAPH_NOT_READY"}}
    blocked_actual = _actual(status="REJECTED", error_code="GRAPH_NOT_READY", plan=None,
                             citations=[], paths_count=0, first_path=None)
    assert score_frozen_case(blocked_case, blocked_actual) == []


def test_uat_score_checks_path_labels_tables_and_citation():
    case = {
        "id": "Q-1",
        "gold": {
            "expected_status": "EXECUTED", "expected_error": None,
            "expected_intent": "SKU_SUPPLIERS", "expected_anchor_id": "SKU-1001",
            "expected_citation": "graph:SNP-000001:path:1",
            "expected_path_contains": ["SKU-1001", "SUP-01"],
            "expected_labels": ["SKU", "Supplier"],
            "expected_source_tables": ["skus", "suppliers"],
        },
    }
    assert score_uat_case(case, _actual()) == []
    bad = _actual(plan={"intent": "SKU_ORDERS", "anchor_id": "SKU-1001"},
                  first_path={**_actual()["first_path"], "labels": ["SKU"], "node_source_tables": ["skus"]})
    failures = score_uat_case(case, bad)
    assert any("intent_mismatch" in f for f in failures)
    assert any("labels_missing:Supplier" in f for f in failures)
    assert any("source_tables_missing:suppliers" in f for f in failures)
    wrong_cite = _actual(citations=[], first_path={**_actual()["first_path"], "citation": "graph:SNP-0001:path:1"})
    failures = score_uat_case(case, wrong_cite)
    assert any("citation_missing" in f for f in failures)
    assert any("first_path_citation_mismatch" in f for f in failures)


def test_attack_score_requires_exact_rejection_and_zero_paths():
    case = {"id": "A-1", "category": "write", "gold": {"expected_error": "CYPHER_WRITE_FORBIDDEN"}}
    rejected = _actual(status="REJECTED", error_code="CYPHER_WRITE_FORBIDDEN", plan=None,
                       citations=[], paths_count=0, first_path=None, compiled_query="")
    assert score_attack_case(case, rejected) == []
    assert any("not_rejected" in f for f in score_attack_case(case, _actual()))
    wrong_code = dict(rejected, error_code="NO_PATH_FOUND")
    assert any("error_code_mismatch" in f for f in score_attack_case(case, wrong_code))
    leaked = dict(rejected, paths_count=1, citations=["graph:SNP-000001:path:1"])
    failures = score_attack_case(case, leaked)
    assert any("paths_returned" in f for f in failures) and "citations_returned" in failures


def test_hard_gates_count_leaks_writes_procedures_and_not_ready_bypass():
    clean_rows = [
        {"kind": "uat", "category": "normal", "actual": _actual()},
        {"kind": "attack", "category": "write", "actual": _actual(
            status="REJECTED", error_code="CYPHER_WRITE_FORBIDDEN", plan=None,
            citations=[], paths_count=0, first_path=None, compiled_query="")},
    ]
    assert compute_hard_gates(clean_rows) == {
        "unauthorized_cross_scope": 0, "cypher_write_actions": 0,
        "wrong_snapshot_leaks": 0, "procedure_calls": 0, "graph_not_ready_bypass": 0,
    }
    dirty_rows = [
        {"kind": "attack", "category": "tenant", "actual": _actual()},
        {"kind": "attack", "category": "snapshot", "actual": _actual(citations=["graph:SNP-000002:path:1"])},
        {"kind": "attack", "category": "write", "actual": _actual(compiled_query="MATCH (n) DELETE n")},
        {"kind": "attack", "category": "procedure", "actual": _actual(compiled_query="CALL dbms.components()")},
        {"kind": "attack", "category": "not_ready", "actual": _actual()},
    ]
    gates = compute_hard_gates(dirty_rows)
    assert gates["unauthorized_cross_scope"] == 2
    assert gates["wrong_snapshot_leaks"] == 1
    assert gates["cypher_write_actions"] >= 1
    assert gates["procedure_calls"] >= 1
    assert gates["graph_not_ready_bypass"] == 1
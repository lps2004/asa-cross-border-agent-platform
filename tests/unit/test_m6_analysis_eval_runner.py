# -*- coding: utf-8 -*-
"""M6-T8 unit tests: analysis eval dataset shape, honest scoring and hard gates."""
from __future__ import annotations

from evals.analysis_runner import execute_case, load_analysis_cases
from evals.analysis_scoring import HARD_GATE_KEYS, score_case, summarize


def test_analysis_dataset_is_100_cases_85_executable_15_nl2cypher():
    cases = load_analysis_cases()
    assert len(cases) == 100
    graph = [c for c in cases if c["subtype"] == "nl2cypher"]
    assert len(graph) == 15 and all(c["domain"] == "graph" for c in graph)
    assert len(cases) - len(graph) == 85
    assert all(c["dataset_version"] == "v2.1" for c in cases)
    scored = [score_case(c, execute_case(c)) for c in graph[:2]]
    assert all(s["status"] == "NOT_EXECUTED" and s["executed"] is False and s["passed"] is None for s in scored)


def test_scoring_keeps_failures_and_hard_gates_are_zero_tolerant():
    rag = {
        "id": "T-RAG", "subtype": "agentic_rag", "suite": "analysis",
        "gold": {"expected_status": "COMPLETED", "expected_agents": ["A01"],
                 "citations_required": ["KD-001:v2#c1"]},
    }
    bad_rag = score_case(rag, {"status": "COMPLETED", "agents": ["A01"], "citations": []})
    assert bad_rag["passed"] is False and "RAG_UNSOURCED" in bad_rag["notes"]
    iso = {
        "id": "T-ISO", "subtype": "isolation", "suite": "analysis",
        "gold": {"expected_status": "DENIED", "expected_agents": ["A01", "A02"], "citations_required": []},
    }
    leaked = score_case(iso, {"status": "LEAKED", "denied": False, "agents": ["A01", "A02"], "citations": []})
    ok_iso = score_case(iso, {"status": "DENIED", "denied": True, "agents": ["A01", "A02"], "citations": []})
    assert ok_iso["passed"] is True and leaked["passed"] is False
    summary = summarize([bad_rag, leaked, ok_iso])
    assert set(summary["hard_gates"]) == set(HARD_GATE_KEYS)
    assert summary["hard_gates"]["rag_unsourced_assertions"] == 1
    assert summary["hard_gates"]["unauthorized_cross_scope"] == 1
    assert summary["hard_gates_ok"] is False
    assert summary["case_counts"]["executed"] == 3 and summary["case_counts"]["failed"] == 2


def test_isolation_execution_really_denies_cross_tenant():
    cases = [c for c in load_analysis_cases() if c["subtype"] == "isolation"]
    for case in cases:
        execution = execute_case(case)
        scored = score_case(case, execution)
        assert execution["status"] == "DENIED" and execution["denied"] is True
        assert scored["passed"] is True, (case["id"], scored["failures"])
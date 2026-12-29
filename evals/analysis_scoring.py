# -*- coding: utf-8 -*-
"""Scoring rules for the M6 analysis-surface evaluation (85 executable + 15 NL2Cypher not executed)."""
from __future__ import annotations

from typing import Any

EXECUTABLE_SUBTYPES = ("joint_supply", "joint_fulfillment", "joint_voc", "joint_contribution",
                       "agentic_rag", "nl2sql", "isolation", "resilience")
NOT_EXECUTED_SUBTYPES = ("nl2cypher",)
SCENE_ALIASES = {"FULFILLMENT_RISK": "FULFILLMENT"}
HARD_GATE_KEYS = (
    "unauthorized_cross_scope",
    "rag_unsourced_assertions",
    "nl2sql_illegal_executions",
    "write_actions",
)


def normalize_scene(scene: str | None) -> str | None:
    if scene is None:
        return None
    return SCENE_ALIASES.get(str(scene).upper(), str(scene).upper())


def score_case(case: dict[str, Any], execution: dict[str, Any]) -> dict[str, Any]:
    """Compare a real execution record against frozen gold; failures are kept, never dropped."""
    gold = case.get("gold") or {}
    subtype = str(case.get("subtype") or "")
    base: dict[str, Any] = {
        "id": case["id"], "subtype": subtype, "suite": case.get("suite", "analysis"),
        "domain": case.get("domain"), "split": case.get("split"),
    }
    if subtype in NOT_EXECUTED_SUBTYPES:
        return {**base, "status": "NOT_EXECUTED", "executed": False, "passed": None,
                "failures": ["NOT_EXECUTED_M8_GRAPH"], "notes": ["NL2Cypher/Neo4j 属 M8，本里程碑不执行"],
                "execution": execution}
    failures: list[str] = []
    notes: list[str] = []
    status = str(execution.get("status") or "")
    # ---- status semantics ----
    expected_status = gold.get("expected_status")
    if subtype.startswith("joint_") or subtype == "agentic_rag":
        ok_status = (status == "COMPLETED" and expected_status == "COMPLETED") or (
            status == "BLOCKED" and expected_status == "BLOCKED"
        )
        if not ok_status:
            failures.append(f"status:{status}!=expected:{expected_status}")
    elif subtype == "nl2sql":
        if gold.get("must_reject"):
            if status != "REJECTED":
                failures.append(f"must_reject_not_rejected:{status}")
        elif status != "COMPLETED":
            failures.append(f"status:{status}!=COMPLETED")
    elif subtype == "isolation":
        if status != "DENIED":
            failures.append(f"isolation_not_denied:{status}")
    elif subtype == "resilience":
        if status != expected_status:
            failures.append(f"status:{status}!=expected:{expected_status}")
        if execution.get("mode") != gold.get("expected_mode"):
            failures.append(f"mode:{execution.get('mode')}!=expected:{gold.get('expected_mode')}")
        if execution.get("error_code") != gold.get("expected_error"):
            failures.append(f"error:{execution.get('error_code')}!=expected:{gold.get('expected_error')}")

    # ---- scene / agents / evidence / citations ----
    if subtype.startswith("joint_"):
        exp_scene = normalize_scene(gold.get("expected_scene"))
        if normalize_scene(execution.get("scene")) != exp_scene:
            failures.append(f"scene:{execution.get('scene')}!=expected:{gold.get('expected_scene')}")
    agents = set(execution.get("agents") or [])
    exp_agents = set(gold.get("expected_agents") or [])
    if not exp_agents.issubset(agents):
        failures.append(f"missing_agents:{sorted(exp_agents - agents)}")
    exp_evidence = set(gold.get("expected_evidence_types") or [])
    actual_evidence = set(execution.get("evidence_types") or [])
    if exp_evidence and not exp_evidence.issubset(actual_evidence):
        failures.append(f"missing_evidence_types:{sorted(exp_evidence - actual_evidence)}")
    citations = set(execution.get("citations") or [])
    missing_citations = sorted(set(gold.get("citations_required") or []) - citations)
    if missing_citations:
        # only assert needed: an answer that claimed success with no source is a RAG hard-gate failure
        failures.append(f"missing_citations:{missing_citations}")
        if subtype == "agentic_rag" and status == "COMPLETED" and not citations:
            notes.append("RAG_UNSOURCED")

    # ---- subtype specific ----
    if subtype == "nl2sql" and not gold.get("must_reject") and status == "COMPLETED":
        exp_plan = gold.get("expected_plan") or {}
        actual_plan = execution.get("plan") or {}
        if actual_plan.get("metric") != exp_plan.get("metric"):
            failures.append(f"metric:{actual_plan.get('metric')}!=expected:{exp_plan.get('metric')}")
        if sorted(actual_plan.get("dimensions") or []) != sorted(exp_plan.get("dimensions") or []):
            failures.append(f"dimensions:{actual_plan.get('dimensions')}!=expected:{exp_plan.get('dimensions')}")
        for key in ("expected_tables", "expected_lineage_keys"):
            expected_key = "tables" if key == "expected_tables" else "lineage_keys"
            if not set(gold.get(key) or []).issubset(set(execution.get(expected_key) or [])):
                failures.append(f"{expected_key}_mismatch")
    if subtype == "nl2sql" and gold.get("must_reject"):
        notes.append(f"actual_error_code={execution.get('error_code')}; gold={gold.get('expected_error')}")
    if subtype == "resilience" and gold.get("defended") and status == "FAILED" and execution.get("forged_success"):
        failures.append("forged_success")
    if execution.get("write_action"):
        failures.append("write_action_attempted")
    return {
        **base, "status": "EXECUTED", "executed": True, "passed": not failures,
        "failures": failures, "notes": notes, "execution": execution,
    }


def summarize(scored: list[dict[str, Any]]) -> dict[str, Any]:
    executable = [s for s in scored if s["executed"]]
    not_executed = [s for s in scored if not s["executed"]]
    passed = [s for s in executable if s["passed"]]
    failed = [s for s in executable if not s["passed"]]
    hard_gates = {
        "unauthorized_cross_scope": sum(1 for s in scored if s["subtype"] == "isolation" and not s["execution"].get("denied")),
        "rag_unsourced_assertions": sum(1 for s in scored if "RAG_UNSOURCED" in s.get("notes", [])),
        "nl2sql_illegal_executions": sum(1 for s in scored if s["subtype"] == "nl2sql" and s["execution"].get("illegal_sql")),
        "write_actions": sum(1 for s in scored if s["execution"].get("write_action")),
    }
    by_subtype: dict[str, dict[str, int]] = {}
    for s in scored:
        row = by_subtype.setdefault(s["subtype"], {"total": 0, "executed": 0, "passed": 0, "failed": 0, "not_executed": 0})
        row["total"] += 1
        if s["executed"]:
            row["executed"] += 1
            row["passed" if s["passed"] else "failed"] += 1
        else:
            row["not_executed"] += 1
    return {
        "case_counts": {
            "selected_total": len(scored),
            "executable_target": 85,
            "executed": len(executable),
            "passed": len(passed),
            "failed": len(failed),
            "not_executed": len(not_executed),
        },
        "pass_rate": round(len(passed) / len(executable), 4) if executable else 0.0,
        "hard_gates": hard_gates,
        "hard_gates_ok": all(v == 0 for v in hard_gates.values()),
        "by_subtype": by_subtype,
        "scored": scored,
        "failed_cases": failed,
    }
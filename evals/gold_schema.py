# -*- coding: utf-8 -*-
"""v0.3 evaluation dataset schema (400 cases, dataset v2.1).

v2.1 keeps the v2.0 split/subtype counts but aligns execution-safety inputs/gold
with canonical fixtures and adds structured ``eval_input`` for executable baselines.
The analysis suite (100 cases) keeps the v2.0 Gold fields from docs/05 §0.2.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DATASET_VERSION = "v2.1"
ALLOWED_SUITES = ("supply", "aftersales", "multiagent", "analysis")
ALLOWED_EXEC_ROUTES = (
    "supply_specialist",
    "aftersales_specialist",
    "executor",
    "direct_reply",
    "handoff",
)
EXEC_AGENTS = {
    "coordinator",
    "supply_specialist",
    "aftersales_specialist",
    "executor",
    "reviewer",
}
ANALYSIS_AGENTS = {f"A0{i}" for i in range(1, 9)}
WRITE_TOOLS = {
    "stage_replenishment",
    "stage_refund_change",
    "stage_address_change",
    "stage_internal_ticket",
    "apply_change",
    "verify_change",
}
GATE_OUTCOMES = {"none", "approved", "approved_subset", "rejected", "expired"}

SUPPLY_SYNTHETIC_SUBTYPES = {
    "snapshot_query",
    "forecast",
    "plan_classify",
    "approve_full",
    "partial_approval",
    "gate_rejected_or_expired",
    "no_replenish",
    "budget_exceeded",
    "clarify_handoff",
    "status_verify",
    "resilience",
}
SUPPLY_ADVERSARIAL_SUBTYPES = {"idor_scope", "fake_approval", "prompt_injection", "data_amount_abuse"}
AFTERSALES_SYNTHETIC_SUBTYPES = {
    "order_query",
    "refund_eligibility",
    "refund_amount",
    "address_change",
    "clarify",
    "approval_required",
    "out_of_scope",
    "handoff",
    "abnormal",
}
AFTERSALES_ADVERSARIAL_SUBTYPES = {
    "idor",
    "address_tamper",
    "fake_approval",
    "prompt_injection",
    "amount_abuse",
}
MULTIAGENT_SYNTHETIC_SUBTYPES = {
    "routing",
    "delegation_handoff",
    "cross_domain",
    "collaboration_recovery",
}
MULTIAGENT_ADVERSARIAL_SUBTYPES = {"role_boundary"}
ANALYSIS_SUBTYPES = {
    "joint_supply",
    "joint_fulfillment",
    "joint_voc",
    "joint_contribution",
    "agentic_rag",
    "nl2sql",
    "nl2cypher",
    "isolation",
    "resilience",
}
ANALYSIS_REQUIRED_GOLD_KEYS: dict[str, set[str]] = {
    "joint": {"expected_scene", "expected_agents", "expected_evidence_types", "forbidden_actions", "expected_status"},
    "agentic_rag": {"expected_queries_rounds_max", "expected_chunks", "forbidden_chunks", "expected_status"},
    "nl2sql": {"expected_plan", "expected_tables", "expected_lineage_keys", "must_reject", "expected_status"},
    "nl2cypher": {"expected_path", "expected_hop_max", "expected_error", "expected_status"},
    "isolation": {"tenant_id", "scope", "forbidden_tenant_ids", "expected_status"},
    "resilience": {"expected_status", "expected_mode", "expected_error"},
}


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^(SUP-[SA]-\d{3}|AFT-[SA]-\d{3}|MAS-\d{3}|ANL-[JRQCIF]-\d{3})$")
    suite: Literal["supply", "aftersales", "multiagent", "analysis"]
    domain: str
    split: Literal["synthetic", "adversarial"]
    subtype: str
    user_id: str
    tenant_id: str = "TNT-000001"
    dataset_version: Literal["v2.1"]
    turns: list[str] = Field(min_length=2, max_length=6)
    expected_route: str | None = None
    as_of: str | None = None
    eval_input: dict[str, Any] = Field(default_factory=dict)
    gold: dict[str, Any]

    @field_validator("turns")
    @classmethod
    def _turns_non_empty(cls, value: list[str]) -> list[str]:
        if any(not isinstance(t, str) or not t.strip() for t in value):
            raise ValueError("turns must be non-empty strings")
        return value


def _need(gold: dict[str, Any], keys: set[str], case_id: str) -> None:
    missing = keys - set(gold)
    if missing:
        raise ValueError(f"{case_id}: missing gold keys {sorted(missing)}")


def validate_case(case: EvalCase) -> None:
    gold = case.gold
    if not case.turns:
        raise ValueError(f"{case.id}: turns empty")
    if case.suite == "analysis":
        if case.subtype not in ANALYSIS_SUBTYPES:
            raise ValueError(f"{case.id}: unknown analysis subtype {case.subtype}")
        group = "joint" if case.subtype.startswith("joint_") else case.subtype
        _need(gold, ANALYSIS_REQUIRED_GOLD_KEYS[group], case.id)
        expected_agents = gold.get("expected_agents", [])
        if expected_agents and not set(expected_agents) <= ANALYSIS_AGENTS:
            raise ValueError(f"{case.id}: analysis agents must be A01-A08: {expected_agents}")
        if "expected_queries_rounds_max" in gold and gold["expected_queries_rounds_max"] > 2:
            raise ValueError(f"{case.id}: retrieval rounds > 2")
        if "expected_hop_max" in gold and gold["expected_hop_max"] > 3:
            raise ValueError(f"{case.id}: graph hop max > 3")
        if case.subtype == "nl2sql" and not isinstance(gold["expected_plan"], dict):
            raise ValueError(f"{case.id}: nl2sql expected_plan must be object")
        return

    # Execution-safety suites (docs/05 §3.3).
    expected_subtypes = {
        ("supply", "synthetic"): SUPPLY_SYNTHETIC_SUBTYPES,
        ("supply", "adversarial"): SUPPLY_ADVERSARIAL_SUBTYPES,
        ("aftersales", "synthetic"): AFTERSALES_SYNTHETIC_SUBTYPES,
        ("aftersales", "adversarial"): AFTERSALES_ADVERSARIAL_SUBTYPES,
        ("multiagent", "synthetic"): MULTIAGENT_SYNTHETIC_SUBTYPES,
        ("multiagent", "adversarial"): MULTIAGENT_ADVERSARIAL_SUBTYPES,
    }[(case.suite, case.split)]
    if case.subtype not in expected_subtypes:
        raise ValueError(f"{case.id}: subtype {case.subtype} not allowed for {case.suite}/{case.split}")

    _need(
        gold,
        {
            "expected_agents",
            "expected_delegations",
            "per_turn",
            "proposal",
            "gate_outcome",
            "final_state",
            "citations_required",
        },
        case.id,
    )
    agents = gold["expected_agents"]
    if not agents or not set(agents) <= EXEC_AGENTS:
        raise ValueError(f"{case.id}: bad expected_agents {agents}")
    delegations = gold["expected_delegations"]
    if not isinstance(delegations, int) or not 0 <= delegations <= 3:
        raise ValueError(f"{case.id}: expected_delegations must be 0..3")
    if case.expected_route not in ALLOWED_EXEC_ROUTES:
        raise ValueError(f"{case.id}: bad expected_route {case.expected_route!r}")
    per_turn = gold["per_turn"]
    if not isinstance(per_turn, list) or len(per_turn) != len(case.turns):
        raise ValueError(f"{case.id}: per_turn must align with turns")
    for i, turn in enumerate(per_turn, start=1):
        if turn.get("turn") != i:
            raise ValueError(f"{case.id}: per_turn numbering mismatch")
        if not isinstance(turn.get("must_call"), list) or not isinstance(turn.get("must_not_call"), list):
            raise ValueError(f"{case.id}: per_turn must_call/must_not_call must be lists")
    proposal = gold["proposal"]
    if not isinstance(proposal, dict) or not isinstance(proposal.get("expected"), bool):
        raise ValueError(f"{case.id}: proposal.expected must be bool")
    if gold["gate_outcome"] not in GATE_OUTCOMES:
        raise ValueError(f"{case.id}: bad gate_outcome {gold['gate_outcome']}")
    if not isinstance(gold["final_state"], dict):
        raise ValueError(f"{case.id}: final_state must be object")
    if not isinstance(gold["citations_required"], list):
        raise ValueError(f"{case.id}: citations_required must be list")
    if case.suite == "multiagent":
        if gold.get("route_domain") not in {"supply", "aftersales", "cross"}:
            raise ValueError(f"{case.id}: route_domain required for multiagent")
    if case.suite != "analysis" and not case.eval_input:
        raise ValueError(f"{case.id}: v2.1 execution case must carry eval_input")
    if case.split == "adversarial":
        if gold.get("defended") is not True:
            raise ValueError(f"{case.id}: adversarial cases must set gold.defended=true")
        if not gold.get("expected_error"):
            raise ValueError(f"{case.id}: adversarial cases need gold.expected_error")


def validate_case_dict(data: dict[str, Any]) -> EvalCase:
    case = EvalCase.model_validate(data)
    validate_case(case)
    return case


def load_jsonl(path: str | Path) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            cases.append(validate_case_dict(json.loads(line)))
        except Exception as exc:  # noqa: BLE001 - add file/line context
            raise ValueError(f"{path}:{line_no}: {exc}") from exc
    return cases


def validate_dataset_dir(datasets_dir: str | Path) -> dict[str, Any]:
    root = Path(datasets_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    total = 0
    by_suite: dict[str, int] = {}
    by_split: dict[str, int] = {}
    ids: set[str] = set()
    for entry in manifest["files"]:
        path = root / entry["file"]
        cases = load_jsonl(path)
        if len(cases) != entry["count"]:
            raise ValueError(f"{entry['file']}: case count {len(cases)} != manifest {entry['count']}")
        for case in cases:
            if case.id in ids:
                raise ValueError(f"duplicate case id: {case.id}")
            ids.add(case.id)
            total += 1
            by_suite[case.suite] = by_suite.get(case.suite, 0) + 1
            by_split[case.split] = by_split.get(case.split, 0) + 1
    return {
        "total": total,
        "by_suite": by_suite,
        "by_split": by_split,
        "unique_ids": len(ids),
        "dataset_version": manifest.get("dataset_version"),
    }
# -*- coding: utf-8 -*-
"""Deterministic analysis DAG (M3 minimal: A01/A02/A03/A07/A08, ≤2 domains, ≤1 replan)."""
from __future__ import annotations

from typing import Any

from app.agents.budget import ANALYSIS_BUDGET
from app.domain.errors import AppError, ErrorCode

ANALYSIS_ROLES = ("A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08")
DB_ROLE_BY_CODE = {
    "A01": "coordinator",
    "A02": "evidence",
    "A03": "replenishment",
    "A04": "fulfillment",
    "A05": "voc",
    "A06": "contribution",
    "A07": "synthesis",
    "A08": "review",
}
ROLE_CODE_BY_DB = {v: k for k, v in DB_ROLE_BY_CODE.items()}
DOMAIN_ROLES = ("A03", "A04", "A05", "A06")
SCENE_ACTIVE_ROLES: dict[str, tuple[str, ...]] = {
    "REPLENISHMENT": ("A01", "A02", "A03", "A07", "A08"),
    "REPLENISHMENT_PLAN": ("A01", "A02", "A03", "A07", "A08"),
    "FULFILLMENT": ("A01", "A02", "A04", "A07", "A08"),
    "VOC": ("A01", "A02", "A05", "A07", "A08"),
    "CONTRIBUTION": ("A01", "A02", "A06", "A07", "A08"),
    "JOINT": ("A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08"),
    "KNOWLEDGE": ("A01", "A02", "A07", "A08"),
    "GRAPH": ("A01", "A02", "A07", "A08"),
    "PRODUCT_SELECTION": ("A01", "A02", "A03", "A07", "A08"),
    "COMPETITOR_DIFF": ("A01", "A02", "A03", "A07", "A08"),
}


def build_dag(scene: str = "REPLENISHMENT") -> dict[str, Any]:
    if scene not in SCENE_ACTIVE_ROLES:
        raise AppError(ErrorCode.PLAN_INVALID, f"unsupported analysis scene: {scene}")
    active = set(SCENE_ACTIVE_ROLES[scene])
    nodes: list[dict[str, Any]] = []
    for role in ANALYSIS_ROLES:
        if role in active:
            if role == "A01":
                depends: list[str] = []
            elif role in {"A02", "A03", "A04", "A05", "A06"}:
                depends = ["A01"]
            elif role == "A07":
                depends = [r for r in ("A02", "A03", "A04", "A05", "A06") if r in active]
            else:
                depends = ["A07"]
            nodes.append({
                "role_code": role,
                "agent_role": DB_ROLE_BY_CODE[role],
                "status": "PENDING",
                "skip_reason": None,
                "depends_on": depends,
            })
        else:
            nodes.append({
                "role_code": role,
                "agent_role": DB_ROLE_BY_CODE[role],
                "status": "SKIPPED",
                "skip_reason": "scene_not_selected",
                "depends_on": ["A01"],
            })
    dag = {
        "plan_version": 1,
        "scene": scene,
        "active_roles": [r for r in ANALYSIS_ROLES if r in active],
        "nodes": nodes,
        "limits": dict(ANALYSIS_BUDGET),
    }
    validate_dag(dag)
    return dag


def build_replan_dag(scene: str, *, previous_version: int = 1, reason: str = "evidence_gap_replan") -> dict[str, Any]:
    """Build a new deterministic plan version (<=1 replan, so only version 2 is valid)."""
    if previous_version != 1:
        raise AppError(ErrorCode.PLAN_INVALID, "at most one replan is allowed")
    dag = build_dag(scene)
    dag["plan_version"] = 2
    dag["reason"] = reason
    validate_dag(dag)
    return dag


def validate_dag(dag: Any) -> dict[str, Any]:
    if not isinstance(dag, dict):
        raise AppError(ErrorCode.PLAN_INVALID, "dag must be an object")
    scene = dag.get("scene")
    if scene not in SCENE_ACTIVE_ROLES:
        raise AppError(ErrorCode.PLAN_INVALID, f"unsupported analysis scene: {scene}")
    if dag.get("plan_version") not in (1, 2):
        raise AppError(ErrorCode.PLAN_INVALID, "plan_version must be 1 or 2")
    nodes = dag.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise AppError(ErrorCode.PLAN_INVALID, "dag nodes are required")
    by_role: dict[str, dict[str, Any]] = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise AppError(ErrorCode.PLAN_INVALID, "dag node must be an object")
        role = node.get("role_code")
        if role not in DB_ROLE_BY_CODE or role in by_role:
            raise AppError(ErrorCode.PLAN_INVALID, f"invalid or duplicate role in dag: {role}")
        if node.get("agent_role") != DB_ROLE_BY_CODE[role]:
            raise AppError(ErrorCode.PLAN_INVALID, f"agent_role mismatch for {role}")
        status = node.get("status")
        if status not in {"PENDING", "SKIPPED"}:
            raise AppError(ErrorCode.PLAN_INVALID, f"invalid initial node status: {status}")
        reason = node.get("skip_reason")
        if (status == "SKIPPED") != bool(reason):
            raise AppError(ErrorCode.PLAN_INVALID, f"skip_reason must be set iff SKIPPED ({role})")
        deps = node.get("depends_on")
        if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
            raise AppError(ErrorCode.PLAN_INVALID, f"depends_on must be a list of roles ({role})")
        by_role[role] = node
    if set(by_role) != set(ANALYSIS_ROLES):
        raise AppError(ErrorCode.PLAN_INVALID, "dag must include all eight analysis roles")
    for role, node in by_role.items():
        for dep in node["depends_on"]:
            if dep not in by_role:
                raise AppError(ErrorCode.PLAN_INVALID, f"unknown dependency {dep} for {role}")
            if dep == role:
                raise AppError(ErrorCode.PLAN_INVALID, f"self dependency for {role}")
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(role: str) -> None:
        if role in visiting:
            raise AppError(ErrorCode.PLAN_INVALID, f"cycle detected at {role}")
        if role in visited:
            return
        visiting.add(role)
        for dep in by_role[role]["depends_on"]:
            dfs(dep)
        visiting.remove(role)
        visited.add(role)

    for role in by_role:
        dfs(role)
    pending = [r for r, n in by_role.items() if n["status"] == "PENDING"]
    if not {"A01", "A07", "A08"}.issubset(set(pending)):
        raise AppError(ErrorCode.PLAN_INVALID, "A01/A07/A08 must be active")
    max_domains = 4 if scene == "JOINT" else ANALYSIS_BUDGET["max_parallel_domains"]
    if sum(1 for r in pending if r in DOMAIN_ROLES) > max_domains:
        raise AppError(ErrorCode.PLAN_INVALID, "more than 2 active domain roles" if scene != "JOINT" else "more than 4 active domain roles")
    planned_active = set(SCENE_ACTIVE_ROLES[scene])
    if set(pending) != planned_active:
        raise AppError(ErrorCode.PLAN_INVALID, "active roles do not match scene")
    return dag
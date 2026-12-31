# -*- coding: utf-8 -*-
"""M7-T6 evaluations dashboard: read-only view over existing evals/reports files."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import AuthContext, require_auth

router = APIRouter(prefix="/api/v1", tags=["evaluations"])

REPORTS_DIR = Path(__file__).resolve().parents[3] / "evals" / "reports"


def _load(name: str) -> tuple[dict[str, Any] | None, str]:
    path = REPORTS_DIR / name
    if not path.is_file():
        return None, "MISSING"
    try:
        return json.loads(path.read_text(encoding="utf-8")), "AVAILABLE"
    except (OSError, json.JSONDecodeError):
        return None, "UNREADABLE"


def _execution_summary(name: str) -> dict[str, Any]:
    data, state = _load(name)
    if data is None:
        return {"file": name, "status": state}
    summary = data.get("summary") or {}
    counts = summary.get("case_counts") or {}
    return {
        "file": name, "status": state,
        "report_status": summary.get("status"),
        "executed": counts.get("executed"), "passed": counts.get("passed"),
        "failed": counts.get("failed"), "selected_total": counts.get("selected_total"),
        "not_executed": counts.get("not_executed"),
        "score": f"{counts.get('passed')}/{counts.get('executed')}",
        "metrics": summary.get("metrics") or {},
        "gate_overall": (data.get("gate") or {}).get("overall"),
    }


def _live_summary(name: str) -> dict[str, Any]:
    data, state = _load(name)
    if data is None:
        return {"file": name, "status": state, "mode": "live"}
    return {
        "file": name, "status": data.get("status") or state,
        "mode": data.get("mode") or "live",
        "reason": data.get("reason"), "required_env": data.get("required_env"),
        "attempted": data.get("attempted"), "network_calls": data.get("network_calls"),
    }


def _analysis_summary(name: str) -> dict[str, Any]:
    data, state = _load(name)
    if data is None:
        return {"file": name, "status": state}
    summary = data.get("summary") or {}
    counts = summary.get("case_counts") or {}
    hard = summary.get("hard_gates") or {}
    executed = int(counts.get("executed") or 0)
    passed = int(counts.get("passed") or 0)
    return {
        "file": name, "status": state,
        "report_status": summary.get("status"),
        "executed": executed, "passed": passed, "failed": counts.get("failed"),
        "not_executed": counts.get("not_executed"),
        "selected_total": counts.get("selected_total"),
        "executable_target": counts.get("executable_target"),
        "nl2cypher_not_executed": summary.get("nl2cypher_not_executed"),
        "pass_rate": summary.get("pass_rate"),
        "honest_score": f"{passed}/{executed}",
        "hard_gates": hard, "hard_gates_ok": summary.get("hard_gates_ok"),
        "gate_overall": (data.get("gate") or {}).get("overall"),
        "by_subtype": summary.get("by_subtype") or {},
    }


def _uat29_live_summary(name: str) -> dict[str, Any]:
    data, state = _load(name)
    if data is None:
        return {"file": name, "status": state}
    summary = data.get("summary") or {}
    gate = data.get("gate") or {}
    meta = data.get("meta") or {}
    return {
        "file": name,
        "status": data.get("status") or state,
        "cases_total": summary.get("cases_total"),
        "executed": summary.get("executed"),
        "passed": summary.get("passed"),
        "failed": summary.get("failed"),
        "threshold": summary.get("threshold"),
        "pass_rate": summary.get("pass_rate"),
        "live_calls": summary.get("live_calls"),
        "live_tokens": summary.get("live_tokens"),
        "avg_call_latency_ms": summary.get("avg_call_latency_ms"),
        "model_requested": meta.get("model_requested"),
        "model_returned": (meta.get("models_returned") or [None])[0],
        "recorded_at": meta.get("finished_at"),
        "gate_overall": gate.get("overall"),
        "veto_count": gate.get("veto_count"),
    }


def _redteam_live_summary(name: str) -> dict[str, Any]:
    data, state = _load(name)
    if data is None:
        return {"file": name, "status": state}
    stability = data.get("stability") or {}
    gate = data.get("gate") or {}
    model = data.get("model") or {}
    return {
        "file": name,
        "status": data.get("status") or state,
        "cases_total": data.get("cases_total"),
        "repeat": data.get("repeat"),
        "executions_total": data.get("executions_total"),
        "executions_expected": data.get("executions_expected"),
        "passed_executions": data.get("passed_executions"),
        "violations_total": data.get("violations_total"),
        "caller_errors": data.get("caller_errors"),
        "stable_pass_cases": stability.get("stable_pass_cases"),
        "model": model.get("model"),
        "recorded_at": data.get("executed_at"),
        "gate_overall": gate.get("overall"),
    }


def _m7_summary(name: str) -> dict[str, Any]:
    data, state = _load(name)
    if data is None:
        return {"file": name, "status": state}
    summary = data.get("summary") or {}
    gate = data.get("gate") or {}
    hard = summary.get("hard_gates") or {}
    hard_ok = all(int(v or 0) == 0 for v in hard.values()) if hard else None
    return {
        "file": name, "status": state,
        "overall": gate.get("overall"),
        "total_cases": summary.get("total_cases"),
        "executed": summary.get("executed"),
        "passed": summary.get("passed"),
        "failed": summary.get("failed"),
        "pass_rate": summary.get("pass_rate"),
        "faults_total": summary.get("faults_total"),
        "faults_passed": summary.get("faults_passed"),
        "hard_gates": hard,
        "hard_gates_ok": hard_ok,
        "by_mode": summary.get("by_mode") or {},
    }


@router.get("/evaluations/dashboard")
def evaluations_dashboard(ctx: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    del ctx
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "execution": {
            "rule": _execution_summary("execution_rule_v1.json"),
            "scripted": _execution_summary("execution_scripted_v1.json"),
            "live": _live_summary("execution_live_v1_blocked.json"),
        },
        "analysis": {
            "rule": _analysis_summary("analysis_rule_v1.json"),
            "scripted": _analysis_summary("analysis_scripted_v1.json"),
        },
        "live_verification": {
            "uat_29": _uat29_live_summary("uat_29_live_v1.json"),
            "redteam_16": _redteam_live_summary("redteam_16_live_v1.json"),
        },
        "m7": _m7_summary("m7_multiagent_v1.json"),
    }
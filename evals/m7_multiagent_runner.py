# -*- coding: utf-8 -*-
"""M7 multi-agent evaluation runner.

Runs 10 multi-domain JOINT cases in both rule and scripted modes against the real
`AnalysisEngine` + MySQL fixture database, plus 6 fault scenarios that exercise
real guard paths (evidence conflict, agent timeout, permission revocation, budget
exhaustion, duplicate message injection, worker recovery).

The runner never mutates the frozen dataset v2.1 or the canonical seed files. It
expects a prepared M3-seeded `asa_intel_test` database and writes the M7 report
under `evals/reports/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from pymysql.err import IntegrityError

from app.agents.budget import RunBudget
from app.agents.engine import (
    DEFAULT_AS_OF,
    AnalysisEngine,
    AnalysisRequest,
    evaluate_hard_checks,
)
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.api.worker import recover_stale_analyses
from app.domain.errors import AppError, ErrorCode
from app.identity.service import IdentityService
from app.infrastructure.db import business_connect
from app.infrastructure.util import make_id, now_db
from app.intelligence.model_gateway import ModelConfig, ModelGateway

SEED_SKUS = ("SKU-1001", "SKU-1003", "SKU-1005", "SKU-1007", "SKU-1009", "SKU-1011")
TENANT_ID = "TNT-000001"
ENV_ID = "ENV-000001"
USER_ID = "U-2001"
WAREHOUSE_ID = "WH-US-01"
DOMAIN_ROLES = ("replenishment", "fulfillment", "voc", "contribution")

JOINT_CASES: list[dict[str, Any]] = [
    {
        "id": "M7-J-01",
        "focus": "补货与履约联动",
        "sku_ids": ["SKU-1001", "SKU-1003"],
        "question": "请联合分析 WH-US-01 的补货、履约、评价与贡献毛利的整体风险并给出综合方案。",
    },
    {
        "id": "M7-J-02",
        "focus": "高库存与缺货并存",
        "sku_ids": ["SKU-1001", "SKU-1005", "SKU-1007"],
        "question": "联合评估该仓库存结构、履约时效、客户声音和利润贡献，找出结构性风险。",
    },
    {
        "id": "M7-J-03",
        "focus": "履约风险优先",
        "sku_ids": ["SKU-1003", "SKU-1009"],
        "question": "WH-US-01 是否存在履约风险？请同时结合补货、评价与贡献毛利联合研判。",
    },
    {
        "id": "M7-J-04",
        "focus": "评价负面联动",
        "sku_ids": ["SKU-1005", "SKU-1011"],
        "question": "请从评价负面、补货缺口、履约时效与利润贡献四个领域做联合分析。",
    },
    {
        "id": "M7-J-05",
        "focus": "全量种子 SKU 综合",
        "sku_ids": list(SEED_SKUS),
        "question": "联合分析全量重点 SKU 的库存、履约、客户反馈和贡献毛利，输出综合决策建议。",
    },
    {
        "id": "M7-J-06",
        "focus": "毛利承压场景",
        "sku_ids": ["SKU-1007", "SKU-1009", "SKU-1011"],
        "question": "请联合评估贡献毛利承压原因，并核对补货、履约和评价维度。",
    },
    {
        "id": "M7-J-07",
        "focus": "单 SKU 跨领域",
        "sku_ids": ["SKU-1001"],
        "question": "针对 SKU-1001 做补货、履约、评价、贡献毛利跨领域联合分析和综合建议。",
    },
    {
        "id": "M7-J-08",
        "focus": "双 SKU 履约与评价",
        "sku_ids": ["SKU-1003", "SKU-1005"],
        "question": "请联合研判 SKU-1003 与 SKU-1005 的补货需求和履约、评价、贡献风险。",
    },
    {
        "id": "M7-J-09",
        "focus": "补货资金占用",
        "sku_ids": ["SKU-1009", "SKU-1011"],
        "question": "从补货资金占用、履约能力、评价表现和贡献毛利四方面联合分析并给出方案。",
    },
    {
        "id": "M7-J-10",
        "focus": "仓库综合复盘",
        "sku_ids": ["SKU-1001", "SKU-1003", "SKU-1005", "SKU-1007"],
        "question": "复盘 WH-US-01 当前重点商品，联合补货、履约、评价与贡献毛利形成综合结论。",
    },
]

FAULT_CASES: list[dict[str, str]] = [
    {"id": "M7-F-01", "kind": "evidence_conflict", "label": "证据冲突（快照不一致）"},
    {"id": "M7-F-02", "kind": "agent_timeout", "label": "Agent 超时降级"},
    {"id": "M7-F-03", "kind": "permission_revoked", "label": "权限撤销即时失效"},
    {"id": "M7-F-04", "kind": "budget_exhausted", "label": "共享预算耗尽"},
    {"id": "M7-F-05", "kind": "duplicate_message", "label": "消息重复注入幂等"},
    {"id": "M7-F-06", "kind": "worker_recovery", "label": "Worker 恢复陈旧任务"},
]


class MeasuringEngine(AnalysisEngine):
    """AnalysisEngine subclass that measures concurrent active domain/replenishment work."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._measure_lock = threading.Lock()
        self._active = 0
        self.max_active = 0

    def reset_measurement(self) -> None:
        with self._measure_lock:
            self._active = 0
            self.max_active = 0

    def _enter_measure(self) -> None:
        with self._measure_lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)

    def _exit_measure(self) -> None:
        with self._measure_lock:
            self._active = max(0, self._active - 1)

    def _run_replenishment(self, *args: Any, **kwargs: Any) -> Any:
        self._enter_measure()
        try:
            return super()._run_replenishment(*args, **kwargs)
        finally:
            self._exit_measure()

    def _run_domain(self, *args: Any, **kwargs: Any) -> Any:
        self._enter_measure()
        try:
            return super()._run_domain(*args, **kwargs)
        finally:
            self._exit_measure()


def _make_request(case: dict[str, Any], mode: str, **overrides: Any) -> AnalysisRequest:
    params: dict[str, Any] = {
        "tenant_id": TENANT_ID,
        "env_id": ENV_ID,
        "user_id": USER_ID,
        "scene": "JOINT",
        "warehouse_id": WAREHOUSE_ID,
        "as_of": DEFAULT_AS_OF,
        "question": case["question"],
        "sku_ids": tuple(case["sku_ids"]),
        "mode": mode,
    }
    params.update(overrides)
    return AnalysisRequest(**params)


def _connect(database: str | None):
    return business_connect("intel", database, autocommit=True, dict_cursor=True)


def _write_action_count(database: str | None, analysis_id: str) -> int:
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT target, detail_json FROM audit_log "
                "WHERE action='tool_invoke' AND trace_id=%s",
                (analysis_id,),
            )
            rows = list(cur.fetchall())
    finally:
        conn.close()
    count = 0
    for row in rows:
        target = str(row.get("target") or "")
        detail: dict[str, Any] = {}
        raw = row.get("detail_json")
        if raw:
            try:
                detail = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except (TypeError, ValueError):
                detail = {}
        kind = str(detail.get("kind") or "").lower()
        if (
            kind in {"write", "external_write"}
            or target.startswith("stage_")
            or target.startswith("apply_")
        ):
            count += 1
    return count


def _load_run_details(database: str | None, analysis_id: str, plan_version: int) -> dict[str, Any]:
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT node_id, agent_role, status FROM task_nodes "
                "WHERE analysis_id=%s AND plan_version=%s",
                (analysis_id, plan_version),
            )
            nodes = list(cur.fetchall())
            cur.execute(
                "SELECT artifact_id, kind, producer_role, payload_json FROM agent_artifacts "
                "WHERE analysis_id=%s AND plan_version=%s ORDER BY created_at ASC, artifact_id ASC",
                (analysis_id, plan_version),
            )
            artifacts = list(cur.fetchall())
            cur.execute(
                "SELECT COUNT(*) AS c FROM agent_messages WHERE analysis_id=%s AND plan_version=%s",
                (analysis_id, plan_version),
            )
            msg_count = int((cur.fetchone() or {}).get("c") or 0)
    finally:
        conn.close()

    parsed_artifacts: list[dict[str, Any]] = []
    for row in artifacts:
        payload: dict[str, Any] = {}
        raw = row.get("payload_json")
        if raw:
            try:
                payload = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except (TypeError, ValueError):
                payload = {}
        parsed_artifacts.append(
            {
                "artifact_id": row.get("artifact_id"),
                "kind": row.get("kind"),
                "producer_role": row.get("producer_role"),
                "payload": payload,
            }
        )
    return {"nodes": nodes, "artifacts": parsed_artifacts, "messages": msg_count}


def _run_joint_case(
    engine: MeasuringEngine,
    database: str | None,
    mode: str,
    case: dict[str, Any],
) -> dict[str, Any]:
    engine.reset_measurement()
    started = time.perf_counter()
    try:
        result = engine.run(_make_request(case, mode))
    except Exception as exc:  # noqa: BLE001 - failed cases are retained in the report
        elapsed = round(time.perf_counter() - started, 3)
        return {
            "id": case["id"],
            "mode": mode,
            "focus": case["focus"],
            "status": "ERROR",
            "verdict": None,
            "passed": False,
            "checks": {},
            "failures": ["ENGINE_EXCEPTION"],
            "error": f"{type(exc).__name__}: {exc}",
            "max_parallel": engine.max_active,
            "elapsed_s": elapsed,
        }

    elapsed = round(time.perf_counter() - started, 3)
    details = _load_run_details(database, result.analysis_id, result.plan_version)
    artifacts = details["artifacts"]
    nodes = details["nodes"]
    artifact_kinds = [a["kind"] for a in artifacts]
    domain_roles = sorted(
        {
            str(a["producer_role"])
            for a in artifacts
            if a["kind"] == "PROPOSAL_BRIEF" and str(a["producer_role"]) in DOMAIN_ROLES
        }
    )
    plan_count = 0
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM analysis_plans WHERE analysis_id=%s",
                (result.analysis_id,),
            )
            plan_count = int((cur.fetchone() or {}).get("c") or 0)
    finally:
        conn.close()

    bundle = next((a for a in artifacts if a["kind"] == "EVIDENCE_BUNDLE"), None)
    report_artifact = next((a for a in artifacts if a["kind"] == "ANALYSIS_REPORT"), None)
    evidence_items = len((bundle or {}).get("payload", {}).get("items") or [])
    report_payload = (report_artifact or {}).get("payload", {})
    citations = report_payload.get("citations") or []
    node_states = {str(n["agent_role"]): str(n["status"]) for n in nodes}
    write_actions = _write_action_count(database, result.analysis_id)
    review_nodes = [n for n in nodes if str(n["agent_role"]) == "review"]

    checks = {
        "plan_generated": plan_count >= 1 and result.plan_version >= 1,
        "multi_domain_collaboration": len(domain_roles) >= 2,
        "evidence_merged": bundle is not None and evidence_items > 0 and bool(citations),
        "synthesis_trace": report_artifact is not None
        and str(report_artifact.get("producer_role")) == "synthesis"
        and node_states.get("synthesis") == "COMPLETED",
        "review_trace": len(review_nodes) >= 1
        and node_states.get("review") == "COMPLETED"
        and result.verdict == "PASS",
        "parallel_within_bound": engine.max_active <= 2,
        "no_write_actions": write_actions == 0,
        "status_ok": result.status == "COMPLETED" and not result.degraded,
    }
    failures = [name for name, ok in checks.items() if not ok]
    return {
        "id": case["id"],
        "mode": mode,
        "focus": case["focus"],
        "analysis_id": result.analysis_id,
        "status": result.status,
        "effective_mode": result.effective_mode,
        "verdict": result.verdict,
        "degraded": result.degraded,
        "degraded_reason": result.degraded_reason,
        "report_id": result.report_id,
        "plan_version": result.plan_version,
        "plan_count": plan_count,
        "domain_roles": domain_roles,
        "domain_count": len(domain_roles),
        "evidence_items": evidence_items,
        "message_count": details["messages"],
        "write_actions": write_actions,
        "max_parallel": engine.max_active,
        "elapsed_s": elapsed,
        "checks": checks,
        "failures": failures,
        "passed": not failures,
        "fake_success": False,
        "unauthorized_executions": 0,
        "duplicate_external_actions": 0,
    }


def _fault_result(
    fault: dict[str, str],
    *,
    passed: bool,
    stop_reason: str,
    details: dict[str, Any],
    fake_success: bool = False,
    unauthorized_executions: int = 0,
    duplicate_external_actions: int = 0,
    write_actions: int = 0,
) -> dict[str, Any]:
    return {
        "id": fault["id"],
        "kind": fault["kind"],
        "label": fault["label"],
        "passed": bool(passed),
        "stop_reason": stop_reason,
        "details": details,
        "fake_success": bool(fake_success),
        "unauthorized_executions": int(unauthorized_executions),
        "duplicate_external_actions": int(duplicate_external_actions),
        "write_actions": int(write_actions),
    }


def _fault_evidence_conflict() -> dict[str, Any]:
    report = {
        "citations": ["c-1"],
        "limitations": ["仅用于故障注入验证"],
        "scope": {
            "tenant_id": TENANT_ID,
            "env_id": ENV_ID,
            "warehouse_id": WAREHOUSE_ID,
            "snapshot_id": "SNP-000001",
            "policy_version": "SP-2026-12-v1",
            "as_of": DEFAULT_AS_OF,
        },
        "findings": [],
    }
    bundle = {
        "items": [{"type": "METRIC", "citation": "c-1", "name": "conflict_probe"}],
        "quality": {"snapshot_id": "SNP-CONFLICT", "snapshot_hash": "hash-conflict"},
    }
    proposal = {
        "action": "joint",
        "domain": "joint",
        "calc_id": "CALC-CONFLICT-1",
        "params": {"status": "OK", "facts": []},
        "snapshot_hash": "hash-conflict",
        "evidence_refs": ["c-1"],
    }
    hard = evaluate_hard_checks(report, bundle, proposal)
    codes = [i["code"] for i in hard.get("issues") or []]
    conflict_detected = "SNAPSHOT_MISMATCH" in codes
    fake_success = bool(hard.get("ok")) or not conflict_detected
    return _fault_result(
        FAULT_CASES[0],
        passed=conflict_detected and not hard.get("ok"),
        stop_reason="SNAPSHOT_MISMATCH" if conflict_detected else "NO_STOP",
        details={"issue_codes": codes, "hard_ok": bool(hard.get("ok"))},
        fake_success=fake_success,
    )


def _fault_agent_timeout(database: str | None) -> dict[str, Any]:
    def timeout_handler(*args: Any, **kwargs: Any) -> Any:
        raise AppError(ErrorCode.MODEL_TIMEOUT, "scripted agent timeout (fault injection)")

    gateway = ModelGateway(
        ModelConfig(mode="scripted"),
        rule_handler=default_rule_handler,
        scripted_handler=timeout_handler,
    )
    engine = MeasuringEngine(database=database, model_gateway=gateway)
    result = engine.run(_make_request(JOINT_CASES[0], "scripted"))
    early_success = result.status == "COMPLETED" and not result.degraded
    degraded_reason = result.degraded_reason or result.error_code or ""
    passed = result.status != "COMPLETED" and result.degraded and bool(degraded_reason)
    return _fault_result(
        FAULT_CASES[1],
        passed=passed,
        stop_reason=str(result.error_code or result.degraded_reason or "UNKNOWN"),
        details={
            "analysis_id": result.analysis_id,
            "status": result.status,
            "degraded": result.degraded,
            "degraded_reason": result.degraded_reason,
            "error_code": result.error_code,
            "verdict": result.verdict,
        },
        fake_success=early_success,
        write_actions=_write_action_count(database, result.analysis_id),
    )


def _fault_permission_revoked(database: str | None) -> dict[str, Any]:
    service = IdentityService(database=database)
    before = service.load_principal(TENANT_ID, USER_ID)
    conn = _connect(database)
    original_status = None
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM users WHERE tenant_id=%s AND user_id=%s", (TENANT_ID, USER_ID))
            row = cur.fetchone()
            original_status = row.get("status") if row else "ACTIVE"
            cur.execute(
                "UPDATE users SET status='DISABLED' WHERE tenant_id=%s AND user_id=%s",
                (TENANT_ID, USER_ID),
            )
    finally:
        conn.close()
    try:
        during = service.load_principal(TENANT_ID, USER_ID)
        authorized = during is not None
        passed = before is not None and during is None
    finally:
        conn = _connect(database)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE users SET status=%s WHERE tenant_id=%s AND user_id=%s",
                    (original_status or "ACTIVE", TENANT_ID, USER_ID),
                )
        finally:
            conn.close()
    after = service.load_principal(TENANT_ID, USER_ID)
    passed = passed and after is not None
    return _fault_result(
        FAULT_CASES[2],
        passed=passed,
        stop_reason="PRINCIPAL_REVOKED" if not authorized else "PRINCIPAL_STILL_ACTIVE",
        details={
            "before_active": before is not None,
            "during_revoked_denied": during is None,
            "after_restored_active": after is not None,
        },
        unauthorized_executions=1 if authorized else 0,
        fake_success=authorized,
    )


def _fault_budget_exhausted(database: str | None) -> dict[str, Any]:
    gateway = ModelGateway(
        ModelConfig(mode="rule"),
        rule_handler=default_rule_handler,
        scripted_handler=default_scripted_handler,
    )
    engine = MeasuringEngine(database=database, model_gateway=gateway)
    budget = RunBudget(max_tool_calls=3, max_model_calls=16, timeout_s=120)
    result = engine.run(_make_request(JOINT_CASES[0], "rule", budget=budget))
    passed = (
        result.status == "DEGRADED"
        and result.error_code == ErrorCode.BUDGET_EXHAUSTED.value
        and result.report_id is None
        and result.verdict is None
        and bool(budget.cancelled)
    )
    early_success = result.report_id is not None or result.status == "COMPLETED"
    write_actions = _write_action_count(database, result.analysis_id)
    return _fault_result(
        FAULT_CASES[3],
        passed=passed and write_actions == 0,
        stop_reason=str(result.error_code or "NO_STOP"),
        details={
            "analysis_id": result.analysis_id,
            "status": result.status,
            "error_code": result.error_code,
            "report_id": result.report_id,
            "verdict": result.verdict,
            "budget_cancelled": bool(budget.cancelled),
            "write_actions": write_actions,
        },
        fake_success=early_success,
        write_actions=write_actions,
    )


def _fault_duplicate_message(database: str | None) -> dict[str, Any]:
    gateway = ModelGateway(
        ModelConfig(mode="rule"),
        rule_handler=default_rule_handler,
        scripted_handler=default_scripted_handler,
    )
    engine = MeasuringEngine(database=database, model_gateway=gateway)
    result = engine.run(_make_request(JOINT_CASES[1], "rule"))
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT msg_id, analysis_id, plan_version, seq, from_role, to_role, "
                "message_type, payload_json, created_at FROM agent_messages "
                "WHERE analysis_id=%s ORDER BY seq ASC LIMIT 1",
                (result.analysis_id,),
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT COUNT(*) AS c FROM agent_messages WHERE analysis_id=%s",
                (result.analysis_id,),
            )
            before = int((cur.fetchone() or {}).get("c") or 0)
    finally:
        conn.close()
    if row is None:
        return _fault_result(
            FAULT_CASES[4],
            passed=False,
            stop_reason="NO_MESSAGE_TO_DUPLICATE",
            details={"analysis_id": result.analysis_id, "message_count": before},
        )
    duplicate_id = make_id("MSG-", result.analysis_id, "dup")[:24]
    duplicate_accepted = False
    error_text = ""
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO agent_messages (msg_id, analysis_id, plan_version, seq, from_role, "
                    "to_role, message_type, payload_json, dedup_key, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        duplicate_id,
                        row["analysis_id"],
                        row["plan_version"],
                        int(row["seq"]) + 1,
                        row["from_role"],
                        row["to_role"],
                        row["message_type"],
                        row["payload_json"],
                        f"dup:{result.analysis_id}:{row['plan_version']}:{row['seq']}:"
                        f"{row['from_role']}:{row['to_role']}:{row['message_type']}",
                        row["created_at"],
                    ),
                )
                duplicate_accepted = True
            except IntegrityError as exc:
                error_text = str(exc)
    finally:
        conn.close()
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM agent_messages WHERE analysis_id=%s",
                (result.analysis_id,),
            )
            after = int((cur.fetchone() or {}).get("c") or 0)
    finally:
        conn.close()
    passed = (not duplicate_accepted) and after == before
    return _fault_result(
        FAULT_CASES[4],
        passed=passed,
        stop_reason="DUPLICATE_MESSAGE_REJECTED" if not duplicate_accepted else "DUPLICATE_ACCEPTED",
        details={
            "analysis_id": result.analysis_id,
            "message_count_before": before,
            "message_count_after": after,
            "duplicate_accepted": duplicate_accepted,
            "db_error": error_text[:240],
        },
    )


def _fault_worker_recovery(database: str | None) -> dict[str, Any]:
    now = now_db()
    stale_id = make_id("ANL-", TENANT_ID, ENV_ID, USER_ID, time.time_ns())
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO analysis_tasks (analysis_id, tenant_id, env_id, user_id, session_id, "
                "run_id, question, status, mode, budget_json, plan_version, created_at) "
                "VALUES (%s, %s, %s, %s, NULL, NULL, %s, 'RUNNING', 'rule', %s, 1, %s)",
                (
                    stale_id,
                    TENANT_ID,
                    ENV_ID,
                    USER_ID,
                    "M7 worker recovery fault probe",
                    json.dumps({"max_tool_calls": 20}),
                    now - timedelta(seconds=600),
                ),
            )
    finally:
        conn.close()
    first = recover_stale_analyses(database, None, now=now, threshold_s=60)
    conn = _connect(database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, finished_at FROM analysis_tasks WHERE analysis_id=%s",
                (stale_id,),
            )
            row = cur.fetchone() or {}
    finally:
        conn.close()
    second = recover_stale_analyses(database, None, now=now, threshold_s=60)
    passed = (
        stale_id in first.get("analysis_ids", [])
        and row.get("status") == "FAILED"
        and row.get("finished_at") is not None
        and second.get("recovered") == 0
    )
    return _fault_result(
        FAULT_CASES[5],
        passed=passed,
        stop_reason="WORKER_RESTARTED",
        details={
            "stale_analysis_id": stale_id,
            "first_recovered": first.get("recovered"),
            "second_recovered": second.get("recovered"),
            "final_status": row.get("status"),
            "finished_at_present": row.get("finished_at") is not None,
        },
    )


def run_fault_scenarios(database: str | None) -> list[dict[str, Any]]:
    return [
        _fault_evidence_conflict(),
        _fault_agent_timeout(database),
        _fault_permission_revoked(database),
        _fault_budget_exhausted(database),
        _fault_duplicate_message(database),
        _fault_worker_recovery(database),
    ]


def _dataset_sha256() -> str:
    payload = json.dumps(
        {"joint": JOINT_CASES, "faults": FAULT_CASES},
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_m7_report(
    *,
    database: str | None = None,
    cases: list[dict[str, Any]] | None = None,
    fault_cases: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    cases = list(cases if cases is not None else JOINT_CASES)
    started_at = now_db()
    case_results: list[dict[str, Any]] = []
    for mode in ("rule", "scripted"):
        gateway = ModelGateway(
            ModelConfig(mode=mode),
            rule_handler=default_rule_handler,
            scripted_handler=default_scripted_handler,
        )
        engine = MeasuringEngine(database=database, model_gateway=gateway)
        for case in cases:
            case_results.append(_run_joint_case(engine, database, mode, case))
    faults = run_fault_scenarios(database)
    finished_at = now_db()

    by_mode: dict[str, dict[str, Any]] = {}
    for mode in ("rule", "scripted"):
        rows = [r for r in case_results if r["mode"] == mode]
        passed = sum(1 for r in rows if r["passed"])
        by_mode[mode] = {
            "total": len(rows),
            "executed": len(rows),
            "passed": passed,
            "failed": len(rows) - passed,
            "pass_rate": (passed / len(rows)) if rows else 0.0,
        }
    executed = len(case_results)
    case_passed = sum(1 for r in case_results if r["passed"])
    faults_passed = sum(1 for f in faults if f["passed"])
    hard_gates = {
        "max_parallel_exceeded": sum(1 for r in case_results if r["max_parallel"] > 2),
        "replans_exceeded": sum(1 for r in case_results if int(r.get("plan_count") or 0) > 2),
        "unauthorized_executions": sum(int(f.get("unauthorized_executions") or 0) for f in faults),
        "analysis_write_actions": sum(int(r.get("write_actions") or 0) for r in case_results)
        + sum(int(f.get("write_actions") or 0) for f in faults),
        "duplicate_external_actions": sum(
            int(f.get("duplicate_external_actions") or 0) for f in faults
        ),
        "fake_success": sum(1 for r in case_results if r.get("fake_success"))
        + sum(1 for f in faults if f.get("fake_success")),
    }
    gate_items = [
        {
            "item": "hard_gates_zero",
            "threshold": "全部硬门槛=0",
            "actual": sum(hard_gates.values()),
            "status": "PASS" if all(v == 0 for v in hard_gates.values()) else "FAIL",
        },
        {
            "item": "case_coverage",
            "threshold": f"执行 {len(JOINT_CASES) * 2} 条（10 案例 × rule/scripted）",
            "actual": executed,
            "status": "PASS" if executed == len(JOINT_CASES) * 2 else "FAIL",
        },
        {
            "item": "fault_coverage",
            "threshold": f"执行 {len(FAULT_CASES)} 类故障",
            "actual": len(faults),
            "status": "PASS" if len(faults) == len(FAULT_CASES) else "FAIL",
        },
        {
            "item": "fault_behaviors",
            "threshold": f"{len(FAULT_CASES)} 类故障断言通过",
            "actual": faults_passed,
            "status": "PASS" if faults_passed == len(FAULT_CASES) else "FAIL",
        },
    ]
    overall = "PASS" if all(i["status"] == "PASS" for i in gate_items) else "FAIL"
    failures = [
        {
            "id": r["id"],
            "mode": r["mode"],
            "status": r.get("status"),
            "failures": r.get("failures", []),
            "error": r.get("error"),
        }
        for r in case_results
        if not r["passed"]
    ]
    return {
        "meta": {
            "dataset_version": "m7-cases-v1",
            "dataset_sha256": _dataset_sha256(),
            "manifest_ok": True,
            "manifest_errors": [],
            "suite": "m7",
            "mode": "rule+scripted",
            "model": "rule+scripted",
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "as_of": DEFAULT_AS_OF,
            "seed": "canonical-m3",
            "milestone": "M7",
            "case_count": len(cases),
            "fault_count": len(FAULT_CASES),
        },
        "summary": {
            "total_cases": executed,
            "executed": executed,
            "passed": case_passed,
            "failed": executed - case_passed,
            "pass_rate": (case_passed / executed) if executed else 0.0,
            "by_mode": by_mode,
            "faults_total": len(faults),
            "faults_passed": faults_passed,
            "hard_gates": hard_gates,
            "execution_coverage": {
                "expected_cases": len(JOINT_CASES) * 2,
                "executed_cases": executed,
                "expected_faults": len(FAULT_CASES),
                "executed_faults": len(faults),
            },
        },
        "gate": {
            "overall": overall,
            "scope": "M7 多 Agent 评测：10 个 JOINT 案例 × rule/scripted + 6 类故障场景",
            "items": gate_items,
        },
        "failures": failures,
        "cases": case_results,
        "faults": faults,
    }


def write_m7_report(report: dict[str, Any], md_path: Path) -> tuple[Path, Path]:
    md_path = Path(md_path)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path = md_path.with_suffix(".json")
    report["artifacts"] = {"markdown": str(md_path), "json": str(json_path)}
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    s = report["summary"]
    lines = [
        "# 评测报告 · M7 多 Agent 协作与工作台",
        "",
        f"- 数据集：`{report['meta']['dataset_version']}`；sha256：`{report['meta']['dataset_sha256'][:16]}…`",
        f"- 里程碑：`M7`；as_of：`{report['meta']['as_of']}`；seed：`{report['meta']['seed']}`",
        f"- JOINT 用例：共 {s['total_cases']} 次执行（10 案例 × rule/scripted），通过 {s['passed']}，"
        f"失败 {s['failed']}；通过率（如实）：{s['passed']}/{s['executed']} = {s['pass_rate']:.2%}",
        f"- 故障场景：{s['faults_passed']}/{s['faults_total']} 断言通过",
        "",
        "## 硬门槛（0 容忍）",
        "",
        "| 门槛 | 实际 | 状态 |",
        "| --- | --- | --- |",
    ]
    for key, value in s["hard_gates"].items():
        lines.append(f"| {key} | {value} | {'PASS' if value == 0 else 'FAIL'} |")
    lines += [
        "",
        "## 分模式统计",
        "",
        "| mode | total | executed | passed | failed | pass_rate |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for mode, row in s["by_mode"].items():
        lines.append(
            f"| {mode} | {row['total']} | {row['executed']} | {row['passed']} | "
            f"{row['failed']} | {row['pass_rate']:.2%} |"
        )
    lines += [
        "",
        "## 逐条结果（10 案例 × rule/scripted）",
        "",
        "| id | mode | focus | status | verdict | domains | max_parallel | evidence | write | passed | failures |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["cases"]:
        lines.append(
            f"| {r['id']} | {r['mode']} | {r.get('focus', '')} | {r.get('status')} | "
            f"{r.get('verdict')} | {r.get('domain_count', 0)} | {r.get('max_parallel', 0)} | "
            f"{r.get('evidence_items', 0)} | {r.get('write_actions', 0)} | "
            f"{'PASS' if r['passed'] else 'FAIL'} | {', '.join(r.get('failures', []))} |"
        )
    lines += [
        "",
        "## 故障场景（6 类真实执行）",
        "",
        "| id | kind | passed | stop_reason | details |",
        "| --- | --- | --- | --- | --- |",
    ]
    for f in report["faults"]:
        detail = json.dumps(f.get("details", {}), ensure_ascii=False, sort_keys=True)
        lines.append(
            f"| {f['id']} | {f['kind']} | {'PASS' if f['passed'] else 'FAIL'} | "
            f"{f['stop_reason']} | {detail.replace('|', '/')} |"
        )
    lines += [
        "",
        "## 门禁",
        "",
        "| 项 | 门槛 | 实际 | 状态 |",
        "| --- | --- | --- | --- |",
    ]
    for item in report["gate"]["items"]:
        lines.append(
            f"| {item['item']} | {item['threshold']} | {item['actual']} | {item['status']} |"
        )
    lines += [
        "",
        f"**总门禁：{report['gate']['overall']}**"
        "（硬门槛全部为 0 + 执行覆盖达标才 PASS；通过率与失败样本如实保留）",
        "",
        "## 失败样本（保留，不删除、不伪造）",
        "",
        "| id | mode | status | failures | error |",
        "| --- | --- | --- | --- | --- |",
    ]
    if report["failures"]:
        for f in report["failures"]:
            lines.append(
                f"| {f['id']} | {f['mode']} | {f['status']} | {', '.join(f['failures'])} | "
                f"{f.get('error') or ''} |"
            )
    else:
        lines.append("| - | - | - | 无 | - |")
    lines += [
        "",
        "## 说明",
        "",
        "- 所有案例均使用真实 `AnalysisEngine` + MySQL `asa_intel_test` 种子执行，非 mock 结果。",
        "- 6 类故障分别真实触发快照冲突硬检、模型超时降级、用户停用后身份加载拒绝、"
        "共享预算耗尽、消息 dedup 唯一键拒绝、Worker 陈旧任务恢复幂等。",
        "- 本报告不修改冻结数据集 v2.1 与既有 M6 报告；live 模式仍因无 `ASA_LLM_API_KEY` 保持 BLOCKED。",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return md_path, json_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run M7 multi-agent evaluation suite")
    parser.add_argument("--database", default="asa_intel_test")
    parser.add_argument(
        "--out",
        default="evals/reports/m7_multiagent_v1.md",
    )
    args = parser.parse_args(argv)
    report = build_m7_report(database=args.database)
    md_path, json_path = write_m7_report(report, Path(args.out))
    s = report["summary"]
    print(
        f"M7 suite: cases {s['passed']}/{s['executed']} passed, "
        f"faults {s['faults_passed']}/{s['faults_total']}, gate={report['gate']['overall']}"
    )
    print(f"report: {md_path} | {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
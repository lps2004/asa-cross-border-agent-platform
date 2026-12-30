# -*- coding: utf-8 -*-
"""M3 execution-domain control-plane ledger (runs / agent_runs / delegations).

Enforces the execution-domain invariants that are already encoded in
asa_control DDL and are reused by M4:
* only one active run per session and one RUNNING agent_run per run;
* <= 8 agent_runs and <= 3 delegations per run, delegation depth = 1;
* only coordinator (A01) may delegate; route table is fixed;
* write tools remain X01-only via ToolGateway (M2).
"""
from __future__ import annotations

import time
from typing import Any

from pymysql.err import IntegrityError

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.tools.models import canonical_role

EXECUTION_ROLE_BY_CODE = {
    "A01": "coordinator",
    "A03": "supply_specialist",
    "E01": "aftersales_specialist",
    "X01": "executor",
    "A08": "reviewer",
}
ROLE_CODE_BY_EXECUTION_ROLE = {v: k for k, v in EXECUTION_ROLE_BY_CODE.items()}
DELEGATION_ROUTES = {
    ("supply_specialist", "analyze_supply", "supply"),
    ("aftersales_specialist", "analyze_aftersales", "aftersales"),
    ("executor", "execute_change", "supply"),
    ("executor", "execute_change", "aftersales"),
}
MAX_AGENT_RUNS = 8
MAX_DELEGATIONS = 3
TERMINAL_RUN_STATUSES = {"COMPLETED", "FAILED", "CANCELLED", "EXPIRED"}
AGENT_RUN_STATUSES = {"COMPLETED", "FAILED", "TIMEOUT", "CANCELLED"}


def _execution_role(role_code: str) -> str:
    canonical = canonical_role(role_code)
    if canonical is None or canonical not in EXECUTION_ROLE_BY_CODE:
        raise AppError(ErrorCode.ROLE_VIOLATION, f"not an execution-domain role: {role_code}")
    return EXECUTION_ROLE_BY_CODE[canonical]


class ExecutionControl:
    def __init__(self, database: str | None = None):
        self.database = database

    def _conn(self):
        return business_connect("control", self.database, autocommit=True, dict_cursor=True)

    def create_run(self, session_id: str | None, user_id: str, run_id: str | None = None) -> str:
        if not isinstance(user_id, str) or not user_id.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "user_id is required")
        now = now_db()
        session = session_id or make_id("SES-", user_id, time.time_ns())
        rid = run_id or make_id("RUN-", session, user_id, time.time_ns())
        if len(session) > 24 or len(rid) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "session_id/run_id must be <= 24 chars")
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT session_id FROM sessions WHERE session_id=%s", (session,))
                if cur.fetchone() is None:
                    # Concurrent first runs can race on session creation; the no-op
                    # ON DUPLICATE KEY keeps one session row and lets the runs unique
                    # key decide the single active run below.
                    cur.execute(
                        "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) "
                        "VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE session_id=session_id",
                        (session, user_id, now, now),
                    )
                try:
                    cur.execute(
                        "INSERT INTO runs (run_id, session_id, user_id, status, active, consumer_generation, "
                        " trigger_message_id, final_message_id, error_code, created_at, updated_at, ended_at) "
                        "VALUES (%s,%s,%s,'IN_PROGRESS',1,1,NULL,NULL,NULL,%s,%s,NULL)",
                        (rid, session, user_id, now, now),
                    )
                except IntegrityError as exc:
                    raise AppError(ErrorCode.RUN_ALREADY_ACTIVE, "session already has an active run") from exc
        finally:
            conn.close()
        return rid

    def finish_run(self, run_id: str, status: str = "COMPLETED", error_code: str | None = None) -> None:
        if status not in TERMINAL_RUN_STATUSES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid terminal run status: {status}")
        now = now_db()
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE runs SET status=%s, active=0, error_code=%s, updated_at=%s, ended_at=%s "
                    "WHERE run_id=%s AND status IN ('QUEUED','IN_PROGRESS','REQUIRES_CONFIRMATION','REQUIRES_APPROVAL')",
                    (status, error_code, now, now, run_id),
                )
                if cur.rowcount == 0:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "run not found or already terminal")
        finally:
            conn.close()

    def start_agent_run(self, run_id: str, role_code: str, agent_run_id: str | None = None) -> str:
        role = _execution_role(role_code)
        if len(role_code) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "role_code too long")
        now = now_db()
        arid = agent_run_id or make_id("AR-", run_id, role, time.time_ns())
        if len(arid) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "agent_run_id must be <= 24 chars")
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM runs WHERE run_id=%s", (run_id,))
                run = cur.fetchone()
                if run is None:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "run not found")
                if run["status"] != "IN_PROGRESS":
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "run is not IN_PROGRESS")
                cur.execute("SELECT COUNT(*) AS c FROM agent_runs WHERE run_id=%s", (run_id,))
                if int(cur.fetchone()["c"]) >= MAX_AGENT_RUNS:
                    raise AppError(ErrorCode.AGENT_RUN_LIMIT, "max 8 agent_runs per run")
                try:
                    cur.execute(
                        "INSERT INTO agent_runs (agent_run_id, run_id, agent_role, status, model_calls, "
                        " tool_calls, tokens, elapsed_ms, output_json, error_code, started_at, ended_at) "
                        "VALUES (%s,%s,%s,'RUNNING',0,0,0,0,NULL,NULL,%s,NULL)",
                        (arid, run_id, role, now),
                    )
                except IntegrityError as exc:
                    raise AppError(ErrorCode.AGENT_RUN_ACTIVE, "another agent_run is RUNNING for this run") from exc
        finally:
            conn.close()
        return arid

    def finish_agent_run(
        self, agent_run_id: str, *, status: str = "COMPLETED", output: dict[str, Any] | None = None,
        model_calls: int = 0, tool_calls: int = 0, tokens: int = 0, elapsed_ms: int = 0,
        error_code: str | None = None,
    ) -> None:
        if status not in AGENT_RUN_STATUSES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid agent_run status: {status}")
        if status == "COMPLETED" and not isinstance(output, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "COMPLETED agent_run requires output object")
        if any(int(v) < 0 for v in (model_calls, tool_calls, tokens, elapsed_ms)):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "agent_run counters must be >= 0")
        output_json = canonical_json(output) if status == "COMPLETED" else None
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE agent_runs SET status=%s, model_calls=%s, tool_calls=%s, tokens=%s, elapsed_ms=%s, "
                    " output_json=%s, error_code=%s, ended_at=%s WHERE agent_run_id=%s AND status='RUNNING'",
                    (
                        status, int(model_calls), int(tool_calls), int(tokens), int(elapsed_ms),
                        output_json, error_code, now_db(), agent_run_id,
                    ),
                )
                if cur.rowcount == 0:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "agent_run not found or not RUNNING")
        finally:
            conn.close()

    def open_delegation(
        self, *, run_id: str, from_agent_run_id: str, to_role: str, task_type: str,
        domain: str, brief: dict[str, Any] | None = None, delegation_id: str | None = None,
    ) -> str:
        target_role = canonical_role(to_role)
        target_exec = EXECUTION_ROLE_BY_CODE.get(target_role or "")
        if target_exec not in {"supply_specialist", "aftersales_specialist", "executor"}:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid delegation target: {to_role}")
        if (target_exec, task_type, domain) not in DELEGATION_ROUTES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation route is not allowed")
        if not isinstance(brief, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation brief must be an object")
        now = now_db()
        did = delegation_id or make_id("DLG-", run_id, from_agent_run_id, target_exec, task_type, time.time_ns())
        if len(did) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation_id must be <= 24 chars")
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT run_id, agent_role, status FROM agent_runs WHERE agent_run_id=%s",
                    (from_agent_run_id,),
                )
                src = cur.fetchone()
                if src is None or src["run_id"] != run_id:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "from agent_run not found in run")
                if src["agent_role"] != "coordinator":
                    raise AppError(ErrorCode.ROLE_VIOLATION, "only coordinator may delegate")
                if src["status"] != "RUNNING":
                    raise AppError(ErrorCode.ROLE_VIOLATION, "delegating agent_run must be RUNNING")
                cur.execute("SELECT COUNT(*) AS c FROM delegations WHERE run_id=%s", (run_id,))
                if int(cur.fetchone()["c"]) >= MAX_DELEGATIONS:
                    raise AppError(ErrorCode.DELEGATION_LIMIT, "max 3 delegations per run")
                brief_text = canonical_json(brief)
                cur.execute(
                    "INSERT INTO delegations (delegation_id, run_id, from_agent_run_id, from_role, to_role, "
                    " task_type, domain, depth, status, brief_json, brief_digest, result_json, result_digest, "
                    " error_code, created_at, accepted_at, ended_at) "
                    "VALUES (%s,%s,%s,'coordinator',%s,%s,%s,1,'PENDING',%s,%s,NULL,NULL,NULL,%s,NULL,NULL)",
                    (
                        did, run_id, from_agent_run_id, target_exec, task_type, domain,
                        brief_text, sha256_hex(brief_text), now,
                    ),
                )
        finally:
            conn.close()
        return did

    def accept_delegation(self, delegation_id: str) -> None:
        now = now_db()
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE delegations SET status='ACCEPTED', accepted_at=%s WHERE delegation_id=%s AND status='PENDING'",
                    (now, delegation_id),
                )
                if cur.rowcount == 0:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation not found or not PENDING")
        finally:
            conn.close()

    def complete_delegation(self, delegation_id: str, result: dict[str, Any]) -> None:
        if not isinstance(result, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation result must be an object")
        now = now_db()
        result_text = canonical_json(result)
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE delegations SET status='COMPLETED', result_json=%s, result_digest=%s, ended_at=%s "
                    "WHERE delegation_id=%s AND status='ACCEPTED'",
                    (result_text, sha256_hex(result_text), now, delegation_id),
                )
                if cur.rowcount == 0:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation not found or not ACCEPTED")
        finally:
            conn.close()

    def reject_delegation(self, delegation_id: str, error_code: str | None = None) -> None:
        now = now_db()
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE delegations SET status='REJECTED', error_code=%s, ended_at=%s "
                    "WHERE delegation_id=%s AND status='PENDING'",
                    (error_code, now, delegation_id),
                )
                if cur.rowcount == 0:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "delegation not found or not PENDING")
        finally:
            conn.close()
# -*- coding: utf-8 -*-
"""M7-T5 background analysis worker + stale-analysis recovery.

The worker is deliberately thin: it persists the session/run envelope, runs the
existing deterministic `AnalysisEngine`, and appends typed events to the
append-only control-plane ledger.  It never performs external write actions.
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_futures
from datetime import datetime, timedelta
from typing import Any, Callable

from pymysql.err import IntegrityError

from app.agents.engine import DEFAULT_AS_OF, AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.domain.errors import AppError, ErrorCode
from app.execution.event_log import EventLog
from app.infrastructure.db import business_connect
from app.infrastructure.util import make_id, now_db
from app.intelligence.model_gateway import ModelConfig, ModelGateway


DEFAULT_WORKERS = 4


def _default_max_workers() -> int:
    raw = (os.environ.get("ASA_ANALYSIS_WORKERS") or "").strip()
    if not raw:
        return DEFAULT_WORKERS
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_WORKERS


class AnalysisWorker:
    def __init__(
        self,
        database: str | None = None,
        control_database: str | None = None,
        *,
        engine_factory: Callable[[], AnalysisEngine] | None = None,
        start_background: bool = True,
        max_workers: int | None = None,
    ) -> None:
        self.database = database
        self.control_database = control_database
        self.engine_factory = engine_factory
        self.start_background = start_background
        self.max_workers = max(1, int(max_workers)) if max_workers is not None else _default_max_workers()
        self._executor: ThreadPoolExecutor | None = None
        self._active: dict[str, Future[Any]] = {}
        self._lock = threading.Lock()
        self._closed = False

    # ------------------------------------------------------------- connections
    def _intel(self):
        return business_connect("intel", self.database, autocommit=True, dict_cursor=True)

    def _control(self):
        return business_connect("control", self.control_database, autocommit=True, dict_cursor=True)

    def _gateway(self) -> ModelGateway:
        return ModelGateway(
            ModelConfig.from_env(),
            rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
        )

    def _engine(self) -> AnalysisEngine:
        if self.engine_factory is not None:
            return self.engine_factory()
        return AnalysisEngine(database=self.database, model_gateway=self._gateway())

    def _event_log(self) -> EventLog:
        return EventLog(control_database=self.control_database)

    @staticmethod
    def _iso(value: Any) -> str | None:
        return value.isoformat() if isinstance(value, datetime) else value

    # ------------------------------------------------------------- submission
    def _validate_submission(self, payload: dict[str, Any], principal) -> None:
        question = payload.get("question")
        if not isinstance(question, str) or not question.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "question is required")
        if len(question) > 1000:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "question is too long")
        warehouse_id = payload.get("warehouse_id")
        if not isinstance(warehouse_id, str) or not warehouse_id.startswith("WH-"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "valid warehouse_id is required")
        if not any(g.matches(warehouse_id=warehouse_id) for g in principal.grants):
            raise AppError(ErrorCode.FORBIDDEN, "warehouse is outside authorized scope")
        scene = payload.get("scene")
        if scene is not None:
            from app.agents.dag import SCENE_ACTIVE_ROLES
            if scene not in SCENE_ACTIVE_ROLES:
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported scene: {scene}")
        mode = payload.get("mode")
        configured = self._gateway().config.mode
        if mode is not None and mode != configured:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "mode does not match runtime model configuration")
        sku_ids = payload.get("sku_ids") or []
        if not isinstance(sku_ids, list) or any(not isinstance(s, str) or not s for s in sku_ids):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "sku_ids must be a list of strings")
        session_id = payload.get("session_id")
        if session_id is not None and (not isinstance(session_id, str) or not session_id or len(session_id) > 24):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid session_id")

    def submit(self, principal, env_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._validate_submission(payload, principal)
        now = now_db()
        session_id = payload.get("session_id")
        conn = self._control()
        try:
            with conn.cursor() as cur:
                if session_id:
                    cur.execute("SELECT user_id FROM sessions WHERE session_id=%s", (session_id,))
                    existing = cur.fetchone()
                    if existing is not None and existing["user_id"] != principal.user_id:
                        raise AppError(ErrorCode.FORBIDDEN, "session belongs to another user")
                    if existing is None:
                        cur.execute(
                            "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) VALUES (%s,%s,%s,%s)",
                            (session_id, principal.user_id, now, now),
                        )
                else:
                    session_id = make_id("SES-", principal.user_id, env_id, time.time_ns())
                    cur.execute(
                        "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) VALUES (%s,%s,%s,%s)",
                        (session_id, principal.user_id, now, now),
                    )
                run_id = make_id("RUN-", session_id, principal.user_id, time.time_ns())
                try:
                    cur.execute(
                        "INSERT INTO runs (run_id, session_id, user_id, status, active, consumer_generation, "
                        " created_at, updated_at) VALUES (%s,%s,%s,'QUEUED',1,1,%s,%s)",
                        (run_id, session_id, principal.user_id, now, now),
                    )
                except IntegrityError as exc:
                    raise AppError(ErrorCode.RUN_ALREADY_ACTIVE, "session already has an active run") from exc
        finally:
            conn.close()

        analysis_id = make_id("ANL-", principal.tenant_id, env_id, principal.user_id, run_id, time.time_ns())
        request = AnalysisRequest(
            tenant_id=principal.tenant_id, env_id=env_id, user_id=principal.user_id,
            question=payload["question"].strip(), warehouse_id=payload["warehouse_id"],
            sku_ids=tuple(payload.get("sku_ids") or ()),
            as_of=payload.get("as_of") or DEFAULT_AS_OF,
            scene=payload.get("scene"), knowledge_query=payload.get("knowledge_query"),
            mode=payload.get("mode"), analysis_id=analysis_id, session_id=session_id, run_id=run_id,
        )
        result = {"analysis_id": analysis_id, "run_id": run_id, "session_id": session_id, "status": "QUEUED"}
        if self.start_background:
            self.spawn(request)
        else:
            self.execute(request)
        return result

    @property
    def pending_count(self) -> int:
        """Number of queued or running background analyses tracked by this worker."""
        with self._lock:
            return len(self._active)

    def _executor_for_submit(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._closed:
                raise RuntimeError("analysis worker is shut down")
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self.max_workers, thread_name_prefix="analysis",
                )
            return self._executor

    def spawn(self, request: AnalysisRequest) -> Future[Any]:
        executor = self._executor_for_submit()
        key = request.analysis_id or f"__untracked_{id(request)}"
        future = executor.submit(self.execute, request)
        with self._lock:
            self._active[key] = future

        def _cleanup(done: Future[Any], tracked_key: str = key) -> None:
            with self._lock:
                if self._active.get(tracked_key) is done:
                    self._active.pop(tracked_key, None)

        future.add_done_callback(_cleanup)
        return future

    def wait(self, analysis_id: str, timeout: float = 30.0) -> bool:
        with self._lock:
            future = self._active.get(analysis_id)
        if future is None:
            return True
        done, _ = wait_futures([future], timeout=timeout)
        return bool(done)

    def shutdown(self, *, wait: bool = False, cancel_futures: bool = False) -> None:
        """Stop accepting work and release the bounded executor."""
        with self._lock:
            self._closed = True
            executor = self._executor
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=cancel_futures)
        if wait:
            with self._lock:
                self._active.clear()

    # -------------------------------------------------------------- execution
    def _update_run(self, run_id: str, *, status: str, active: int, error_code: str | None = None) -> None:
        now = now_db()
        conn = self._control()
        try:
            with conn.cursor() as cur:
                if active == 0:
                    cur.execute(
                        "UPDATE runs SET status=%s, active=0, error_code=%s, updated_at=%s, ended_at=%s "
                        "WHERE run_id=%s AND status IN ('QUEUED','IN_PROGRESS','REQUIRES_CONFIRMATION','REQUIRES_APPROVAL')",
                        (status, error_code, now, now, run_id),
                    )
                else:
                    cur.execute(
                        "UPDATE runs SET status=%s, updated_at=%s WHERE run_id=%s",
                        (status, now, run_id),
                    )
        finally:
            conn.close()

    def _touch_session(self, session_id: str | None) -> None:
        if not session_id:
            return
        conn = self._control()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE sessions SET last_active_at=%s WHERE session_id=%s", (now_db(), session_id))
        finally:
            conn.close()

    def _safe_event(self, log: EventLog, **kwargs: Any) -> dict[str, Any] | None:
        try:
            return log.append(**kwargs)
        except Exception:  # noqa: BLE001 - event logging must not mask analysis result
            return None

    def execute(self, request: AnalysisRequest) -> None:
        run_id = request.run_id or ""
        session_id = request.session_id or "SES-UNKNOWN"
        analysis_id = request.analysis_id or ""
        log = self._event_log()
        try:
            if run_id:
                self._update_run(run_id, status="IN_PROGRESS", active=1)
            self._safe_event(
                log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="run.started",
                payload={"analysis_id": analysis_id, "scene": request.scene, "warehouse_id": request.warehouse_id},
            )
            self._safe_event(
                log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="agent.started",
                payload={"analysis_id": analysis_id, "role": "coordinator"},
            )
            result = self._engine().run(request)
            self._safe_event(
                log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="agent.completed",
                payload={"analysis_id": analysis_id, "role": "coordinator", "status": "COMPLETED"},
            )
            if result.degraded:
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="model.degraded",
                    payload={"analysis_id": analysis_id, "reason": result.degraded_reason},
                )
            if result.error_code == ErrorCode.BUDGET_EXHAUSTED.value:
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="budget.exhausted",
                    payload={"analysis_id": analysis_id, "usage": result.usage},
                )
            if result.verdict is not None:
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="review_result",
                    payload={"analysis_id": analysis_id, "verdict": result.verdict},
                )
            evidence_artifact_count = sum(1 for a in result.artifacts if a.get("kind") == "EVIDENCE_BUNDLE")
            if evidence_artifact_count:
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="evidence.recorded",
                    payload={"analysis_id": analysis_id, "artifact_count": evidence_artifact_count,
                             "artifact_ids": [a["artifact_id"] for a in result.artifacts if a.get("kind") == "EVIDENCE_BUNDLE"]},
                )
            for role, status in result.nodes.items():
                if status == "SKIPPED":
                    continue
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="agent.completed",
                    payload={"analysis_id": analysis_id, "role": role, "status": status},
                )
            if result.status in {"COMPLETED", "DEGRADED"}:
                if run_id:
                    self._update_run(run_id, status="COMPLETED", active=0, error_code=result.error_code)
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="run.completed",
                    payload={
                        "analysis_id": analysis_id, "status": result.status, "verdict": result.verdict,
                        "report_id": result.report_id, "degraded": result.degraded,
                    },
                )
            else:
                error_code = result.error_code or result.status
                if run_id:
                    self._update_run(run_id, status="FAILED", active=0, error_code=error_code)
                self._safe_event(
                    log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="run.failed",
                    payload={"analysis_id": analysis_id, "status": result.status, "error_code": error_code},
                )
            self._touch_session(request.session_id)
        except AppError as exc:
            error_code = exc.code.value
            self._mark_failed(request, error_code, log)
        except Exception:  # noqa: BLE001
            self._mark_failed(request, "INTERNAL_ERROR", log)

    def _mark_failed(self, request: AnalysisRequest, error_code: str, log: EventLog) -> None:
        run_id = request.run_id or ""
        session_id = request.session_id or "SES-UNKNOWN"
        now = now_db()
        if request.analysis_id:
            conn = self._intel()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE analysis_tasks SET status='FAILED', finished_at=%s "
                        "WHERE analysis_id=%s AND status IN ('QUEUED','PLANNING','RUNNING')",
                        (now, request.analysis_id),
                    )
                    cur.execute(
                        "UPDATE task_nodes SET status='FAILED', error_code=%s, ended_at=%s "
                        "WHERE analysis_id=%s AND status='RUNNING'",
                        (error_code, now, request.analysis_id),
                    )
            finally:
                conn.close()
        if run_id:
            try:
                self._update_run(run_id, status="FAILED", active=0, error_code=error_code)
            except Exception:  # noqa: BLE001
                pass
        self._safe_event(
            log, run_id=run_id or "RUN-UNKNOWN", session_id=session_id, kind="run.failed",
            payload={"analysis_id": request.analysis_id, "status": "FAILED", "error_code": error_code},
        )
        self._touch_session(request.session_id)


def recover_stale_analyses(
    database: str | None = None,
    control_database: str | None = None,
    *,
    now: datetime | None = None,
    threshold_s: int = 120,
) -> dict[str, Any]:
    """Mark PLANNING/RUNNING analyses older than threshold_s as FAILED (idempotent)."""
    current = now or now_db()
    cutoff = current - timedelta(seconds=int(threshold_s))
    intel = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with intel.cursor() as cur:
            cur.execute(
                "SELECT analysis_id, session_id, run_id, status, created_at FROM analysis_tasks "
                "WHERE status IN ('PLANNING','RUNNING') AND created_at < %s ORDER BY analysis_id ASC",
                (cutoff,),
            )
            stale = list(cur.fetchall())
    finally:
        intel.close()

    recovered: list[str] = []
    log = EventLog(control_database=control_database)
    for task in stale:
        analysis_id = task["analysis_id"]
        conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE analysis_tasks SET status='FAILED', finished_at=%s "
                    "WHERE analysis_id=%s AND status IN ('PLANNING','RUNNING')",
                    (current, analysis_id),
                )
                if cur.rowcount == 0:
                    continue
                cur.execute(
                    "UPDATE task_nodes SET status='FAILED', error_code='WORKER_RESTARTED', ended_at=%s "
                    "WHERE analysis_id=%s AND status='RUNNING'",
                    (current, analysis_id),
                )
        finally:
            conn.close()

        if task.get("run_id"):
            ctrl = business_connect("control", control_database, autocommit=True, dict_cursor=True)
            try:
                with ctrl.cursor() as cur:
                    cur.execute(
                        "UPDATE runs SET status='FAILED', active=0, error_code='WORKER_RESTARTED', "
                        "updated_at=%s, ended_at=%s "
                        "WHERE run_id=%s AND status IN ('QUEUED','IN_PROGRESS','REQUIRES_CONFIRMATION','REQUIRES_APPROVAL')",
                        (current, current, task["run_id"]),
                    )
            finally:
                ctrl.close()
            try:
                log.append(
                    run_id=task["run_id"], session_id=task.get("session_id") or "SES-UNKNOWN",
                    kind="run.failed", at=current,
                    payload={
                        "analysis_id": analysis_id, "error_code": "WORKER_RESTARTED",
                        "status": "FAILED",
                    },
                )
            except Exception:  # noqa: BLE001
                pass
        recovered.append(analysis_id)
    return {"recovered": len(recovered), "analysis_ids": recovered, "cutoff": cutoff.isoformat()}
# -*- coding: utf-8 -*-
"""M7 Runtime API application factory (`:8030` in local development)."""
from __future__ import annotations

import logging
import os
import time
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.deps import resolve_control_database
from app.api.errors import envelope, install_error_handlers, trace_id_for
from app.api.routes import (
    analyses, auth, decisions, evaluations, execution, governance, observability, operations,
    procurement, replenishment, workbench,
)
from app.api.schemas import HealthResponse, ReadyResponse
from app.api.worker import AnalysisWorker
from app.identity.auth import validate_auth_settings
from app.infrastructure.db import business_connect
from app.infrastructure.idempotency import IdempotencyMiddleware
from app.infrastructure.metrics import record_http_request

logger = logging.getLogger("asa.api")


def _select_database(database: str | None) -> str | None:
    return database


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    if route is not None and getattr(route, "path", None):
        return str(route.path)
    path = request.url.path
    for candidate in getattr(request.app.router, "routes", []):
        path_regex = getattr(candidate, "path_regex", None)
        if path_regex is not None and path_regex.match(path):
            return str(getattr(candidate, "path", "unmatched"))
    return "unmatched"


def _project_version() -> str:
    try:
        data = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data["project"]["version"])
    except Exception:  # noqa: BLE001 - packaging metadata must not block API boot
        return "0.3.0"


def create_app(
    database: str | None = None, *, control_database: str | None = None,
    analysis_worker: AnalysisWorker | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            worker = getattr(app.state, "analysis_worker", None)
            shutdown = getattr(worker, "shutdown", None)
            if callable(shutdown):
                shutdown(wait=False)

    app = FastAPI(
        title="ASA Enterprise AI Runtime API",
        version=_project_version(),
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    validate_auth_settings()
    app.state.database = _select_database(database)
    app.state.control_database = control_database or resolve_control_database(database)
    app.state.analysis_worker = analysis_worker or AnalysisWorker(
        database=app.state.database, control_database=app.state.control_database,
    )
    # Trace middleware is declared after this, so it wraps idempotency (outermost).
    app.add_middleware(IdempotencyMiddleware)

    @app.middleware("http")
    async def _trace_middleware(request: Request, call_next):  # noqa: ANN001
        trace = trace_id_for(request)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            elapsed_s = time.perf_counter() - started
            elapsed_ms = round(elapsed_s * 1000, 2)
            record_http_request(request.method, _route_template(request), 500, elapsed_s)
            logger.exception(
                "http_request trace_id=%s method=%s path=%s status=500 latency_ms=%.2f",
                trace, request.method, request.url.path, elapsed_ms,
                extra={
                    "trace_id": trace, "method": request.method, "path": request.url.path,
                    "status": 500, "latency_ms": elapsed_ms,
                },
            )
            raise
        elapsed_s = time.perf_counter() - started
        elapsed_ms = round(elapsed_s * 1000, 2)
        record_http_request(request.method, _route_template(request), response.status_code, elapsed_s)
        response.headers.setdefault("X-Trace-Id", trace)
        logger.info(
            "http_request trace_id=%s method=%s path=%s status=%s latency_ms=%.2f",
            trace, request.method, request.url.path, response.status_code, elapsed_ms,
            extra={
                "trace_id": trace, "method": request.method, "path": request.url.path,
                "status": response.status_code, "latency_ms": elapsed_ms,
            },
        )
        return response

    install_error_handlers(app)

    @app.get("/health", response_model=HealthResponse)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", response_model=ReadyResponse)
    def ready(request: Request):  # noqa: ANN001
        state = request.app.state
        trace = trace_id_for(request)
        try:
            conn = business_connect("intel", state.database, autocommit=True, dict_cursor=True)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 AS ok")
                    cur.fetchone()
                    cur.execute("SELECT 1 FROM analysis_reports LIMIT 1")
                    cur.fetchall()
            finally:
                conn.close()
            ctrl = business_connect("control", state.control_database, autocommit=True, dict_cursor=True)
            try:
                with ctrl.cursor() as cur:
                    cur.execute("SELECT 1 AS ok")
                    cur.fetchone()
            finally:
                ctrl.close()
            model_mode = (os.environ.get("ASA_MODEL_MODE") or "rule").strip().lower()
            return {
                "status": "ready", "database": "ok", "reports": "readable", "model_mode": model_mode,
                "checks": {"intel": "ok", "control": "ok", "analysis_reports": "ok"},
            }
        except Exception:  # noqa: BLE001
            return envelope(
                "SERVICE_UNAVAILABLE", "runtime dependencies are not ready",
                status_code=503, trace_id=trace,
            )

    app.include_router(auth.router)
    app.include_router(workbench.router)
    app.include_router(analyses.router)
    app.include_router(decisions.router)
    app.include_router(governance.router)
    app.include_router(evaluations.router)
    app.include_router(execution.router)
    app.include_router(replenishment.router)
    app.include_router(procurement.router)
    app.include_router(operations.router)
    app.include_router(observability.router)
    return app


__all__ = ["create_app"]
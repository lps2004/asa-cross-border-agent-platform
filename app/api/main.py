# -*- coding: utf-8 -*-
"""M7 Runtime API application factory (`:8030` in local development)."""
from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.deps import resolve_control_database
from app.api.errors import envelope, install_error_handlers, trace_id_for
from app.api.routes import analyses, decisions, evaluations, execution, governance, workbench
from app.api.schemas import HealthResponse, ReadyResponse
from app.api.worker import AnalysisWorker
from app.infrastructure.db import business_connect


def _select_database(database: str | None) -> str | None:
    return database


def create_app(
    database: str | None = None, *, control_database: str | None = None,
    analysis_worker: AnalysisWorker | None = None,
) -> FastAPI:
    app = FastAPI(
        title="ASA Enterprise AI Runtime API",
        version="0.3-m7",
        docs_url="/docs",
        redoc_url=None,
    )
    app.state.database = _select_database(database)
    app.state.control_database = control_database or resolve_control_database(database)
    app.state.analysis_worker = analysis_worker or AnalysisWorker(
        database=app.state.database, control_database=app.state.control_database,
    )

    @app.middleware("http")
    async def _trace_middleware(request: Request, call_next):  # noqa: ANN001
        trace = trace_id_for(request)
        response = await call_next(request)
        response.headers.setdefault("X-Trace-Id", trace)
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
            return {"status": "ready", "database": "ok", "reports": "readable", "model_mode": model_mode}
        except Exception:  # noqa: BLE001
            return envelope(
                "SERVICE_UNAVAILABLE", "runtime dependencies are not ready",
                status_code=503, trace_id=trace,
            )

    app.include_router(workbench.router)
    app.include_router(analyses.router)
    app.include_router(decisions.router)
    app.include_router(governance.router)
    app.include_router(evaluations.router)
    app.include_router(execution.router)
    return app


__all__ = ["create_app"]
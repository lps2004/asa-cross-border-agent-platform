# -*- coding: utf-8 -*-
"""Unified error envelope for the M7 Runtime API (no SQL/stack leakage)."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.domain.errors import AppError, ErrorCode

_STATUS_BY_CODE = {
    ErrorCode.INVALID_ARGUMENT.value: 400,
    ErrorCode.UNAUTHORIZED.value: 401,
    ErrorCode.FORBIDDEN.value: 403,
    ErrorCode.OBJECT_NOT_FOUND.value: 404,
    ErrorCode.BUDGET_EXHAUSTED.value: 429,
    ErrorCode.DATA_INCOMPLETE.value: 422,
}


def trace_id_for(request: Request) -> str:
    existing = getattr(request.state, "trace_id", None)
    if existing:
        return str(existing)
    trace = request.headers.get("X-Trace-Id") or uuid.uuid4().hex[:16]
    request.state.trace_id = trace
    return trace


def envelope(error_code: str, message: str, *, status_code: int, trace_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error_code": error_code, "message": message, "trace_id": trace_id},
        headers={"X-Trace-Id": trace_id},
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):  # noqa: ANN001
        code = exc.code.value if hasattr(exc.code, "value") else str(exc.code)
        status = _STATUS_BY_CODE.get(code, 400)
        return envelope(code, exc.message or code, status_code=status, trace_id=trace_id_for(request))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):  # noqa: ANN001
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(p) for p in first.get("loc", [])) or "request"
        return envelope(
            ErrorCode.INVALID_ARGUMENT.value, f"invalid request parameter: {loc}",
            status_code=400, trace_id=trace_id_for(request),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):  # noqa: ANN001
        code = ErrorCode.OBJECT_NOT_FOUND.value if exc.status_code == 404 else ErrorCode.INVALID_ARGUMENT.value
        message = "resource not found" if exc.status_code == 404 else "request failed"
        return envelope(code, message, status_code=exc.status_code, trace_id=trace_id_for(request))

    @app.exception_handler(Exception)
    async def _unhandled_error(request: Request, exc: Exception):  # noqa: ANN001
        return envelope(
            "INTERNAL_ERROR", "internal server error",
            status_code=500, trace_id=trace_id_for(request),
        )
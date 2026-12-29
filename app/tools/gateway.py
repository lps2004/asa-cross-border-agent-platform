# -*- coding: utf-8 -*-
"""ToolGateway: schema validation, server-side role whitelist, budget, timeout, append-only audit."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import datetime, timezone
from typing import Any, Callable

import jsonschema

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import is_sensitive_key, sanitize_audit
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, sha256_hex
from app.tools.models import ToolContext, ToolOutput, ToolResult, canonical_role
from app.tools.registry import ToolRegistry

Handler = Callable[[ToolContext, dict[str, Any]], ToolOutput]
_SENSITIVE_KEY_PARTS = ("phone", "recipient", "address", "detail", "secret", "token", "password", "api_key")
MAX_AUDIT_STRING = 120


def _sanitize(value: Any, key: str | None = None, depth: int = 0) -> Any:
    if key is not None and is_sensitive_key(key):
        return "[REDACTED]"
    if depth > 4:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {str(k): _sanitize(v, str(k), depth + 1) for k, v in list(value.items())[:30]}
    if isinstance(value, (list, tuple)):
        return [_sanitize(v, None, depth + 1) for v in list(value)[:10]]
    if isinstance(value, str):
        clean = sanitize_audit(value)
        return clean if len(clean) <= MAX_AUDIT_STRING else clean[:MAX_AUDIT_STRING] + "..."
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:MAX_AUDIT_STRING]


class ToolGateway:
    def __init__(
        self,
        registry: ToolRegistry,
        handlers: dict[str, Handler],
        *,
        audit_database: str | None = None,
        max_result_bytes: int = 20 * 1024,
    ):
        self.registry = registry
        self.handlers: dict[str, Handler] = dict(handlers)
        self.audit_database = audit_database if audit_database is not None else registry.database
        self.max_result_bytes = int(max_result_bytes)

    def _audit(
        self,
        ctx: ToolContext,
        *,
        action: str,
        target: str,
        detail: dict[str, Any],
        role_code: str | None,
    ) -> int:
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        actor = (ctx.user_id or ctx.run_id or role_code or "unknown")[:48]
        conn = business_connect("intel", self.audit_database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_log (at, actor, role_code, action, target, detail_json, trace_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (
                        now, actor, (role_code or "")[:16] or None, action[:64], target[:120],
                        canonical_json(sanitize_audit(detail)), (ctx.trace_id or None),
                    ),
                )
                return int(cur.lastrowid)
        finally:
            conn.close()

    @staticmethod
    def _run_with_timeout(handler: Handler, ctx: ToolContext, args: dict[str, Any], timeout_ms: int) -> ToolOutput:
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(handler, ctx, args)
        try:
            return future.result(timeout=timeout_ms / 1000.0)
        except FuturesTimeoutError as exc:
            future.cancel()
            raise AppError(ErrorCode.TOOL_TIMEOUT, f"tool execution exceeded {timeout_ms} ms") from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def invoke(
        self,
        ctx: ToolContext,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        version: str | None = None,
    ) -> ToolResult:
        started = time.monotonic()
        raw_args = args if args is not None else {}
        role = canonical_role(ctx.role_code)
        args_digest = sha256_hex(canonical_json(raw_args)) if isinstance(raw_args, dict) else "-"

        def deny(reason: str, extra: dict[str, Any] | None = None) -> None:
            detail = {
                "tool": tool_name,
                "requested_role": ctx.role_code,
                "canonical_role": role,
                "reason": reason,
                "error_code": ErrorCode.TOOL_NOT_ALLOWED.value,
                "args_digest": args_digest,
            }
            if extra:
                detail.update(extra)
            self._audit(ctx, action="role_violation", target=tool_name, detail=detail, role_code=role)
            raise AppError(ErrorCode.TOOL_NOT_ALLOWED, f"tool not allowed: {tool_name} ({reason})")

        if role is None:
            deny("unknown_role")
        spec = self.registry.resolve(tool_name, version)
        if spec is None:
            deny("unknown_tool")
        assert spec is not None
        if spec.status != "ACTIVE":
            deny("tool_disabled", {"allowed_roles": list(spec.allowed_roles)})
        if role not in spec.allowed_roles:
            deny("role_not_in_whitelist", {"allowed_roles": list(spec.allowed_roles)})
        if not isinstance(raw_args, dict):
            self._audit(
                ctx, action="tool_invalid_args", target=tool_name,
                detail={"error_code": ErrorCode.INVALID_ARGUMENT.value, "reason": "args_not_object"},
                role_code=role,
            )
            raise AppError(ErrorCode.INVALID_ARGUMENT, "tool arguments must be an object")
        try:
            jsonschema.Draft202012Validator(spec.schema).validate(raw_args)
        except jsonschema.ValidationError as exc:
            self._audit(
                ctx, action="tool_invalid_args", target=tool_name,
                detail={
                    "error_code": ErrorCode.INVALID_ARGUMENT.value,
                    "path": str(exc.json_path),
                    "args_digest": args_digest,
                },
                role_code=role,
            )
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"tool arguments failed schema validation at {exc.json_path}") from exc
        except jsonschema.SchemaError as exc:
            self._audit(
                ctx, action="tool_error", target=tool_name,
                detail={"error_code": ErrorCode.TOOL_EXECUTION_FAILED.value, "reason": "invalid_registered_schema"},
                role_code=role,
            )
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "registered tool schema is invalid") from exc

        handler = self.handlers.get(tool_name)
        if handler is None:
            self._audit(
                ctx, action="tool_unavailable", target=tool_name,
                detail={"error_code": ErrorCode.TOOL_NOT_AVAILABLE.value, "args_digest": args_digest},
                role_code=role,
            )
            raise AppError(ErrorCode.TOOL_NOT_AVAILABLE, f"tool handler is not available: {tool_name}")

        if ctx.budget is not None:
            try:
                ctx.budget.reserve_tool_call()
            except AppError as exc:
                self._audit(
                    ctx, action="budget_exhausted", target=tool_name,
                    detail={"error_code": exc.code.value, "args_digest": args_digest},
                    role_code=role,
                )
                raise

        try:
            output = self._run_with_timeout(handler, ctx, raw_args, spec.timeout_ms)
            if not isinstance(output, ToolOutput) or not isinstance(output.result, dict):
                raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "tool handler returned invalid output")
        except AppError as exc:
            action = "tool_timeout" if exc.code == ErrorCode.TOOL_TIMEOUT else "tool_error"
            self._audit(
                ctx, action=action, target=tool_name,
                detail={
                    "error_code": exc.code.value,
                    "message": exc.message[:MAX_AUDIT_STRING],
                    "args_digest": args_digest,
                },
                role_code=role,
            )
            raise
        except Exception as exc:  # noqa: BLE001
            self._audit(
                ctx, action="tool_error", target=tool_name,
                detail={
                    "error_code": ErrorCode.TOOL_EXECUTION_FAILED.value,
                    "exception": type(exc).__name__,
                    "args_digest": args_digest,
                },
                role_code=role,
            )
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "tool handler raised an unexpected error") from exc

        result_bytes = len(canonical_json(output.result).encode("utf-8"))
        if result_bytes > self.max_result_bytes:
            self._audit(
                ctx, action="tool_result_too_large", target=tool_name,
                detail={
                    "error_code": ErrorCode.TOOL_RESULT_TOO_LARGE.value,
                    "result_bytes": result_bytes,
                    "limit": self.max_result_bytes,
                    "args_digest": args_digest,
                },
                role_code=role,
            )
            raise AppError(
                ErrorCode.TOOL_RESULT_TOO_LARGE,
                f"tool result {result_bytes} bytes exceeds limit {self.max_result_bytes}",
            )
        elapsed_ms = int((time.monotonic() - started) * 1000)
        audit_id = self._audit(
            ctx, action="tool_invoke", target=tool_name,
            detail={
                "tool": tool_name,
                "version": spec.version,
                "kind": spec.kind,
                "role": role,
                "args_digest": args_digest,
                "args_keys": sorted(raw_args.keys()),
                "args_summary": _sanitize(raw_args),
                "result_bytes": result_bytes,
                "citations": list(output.citations),
                "elapsed_ms": elapsed_ms,
            },
            role_code=role,
        )
        return ToolResult(
            tool_name=spec.tool_name,
            version=spec.version,
            result=output.result,
            citations=tuple(output.citations),
            elapsed_ms=elapsed_ms,
            audit_id=audit_id,
        )
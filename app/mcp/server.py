# -*- coding: utf-8 -*-
"""M6 read-only MCP server exposing knowledge.search and M8 graph.query via ToolGateway."""
from __future__ import annotations

import json
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.graph.projection import current_snapshot as current_graph_snapshot
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, now_db, sha256_hex
from app.knowledge import KnowledgeService
from app.query.nl2cypher import NL2CypherService, QueryContext as GraphQueryContext
from app.tools.definitions import GENERIC_READ_ROLES
from app.tools.gateway import ToolGateway
from app.tools.models import ToolContext, ToolOutput, ToolResult, ToolSpec
from app.tools.registry import ToolRegistry

_OPTIONAL_ID = {"type": "string", "minLength": 1, "maxLength": 24}

MCP_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "knowledge.search", "1.0.0", "READ", GENERIC_READ_ROLES,
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "tenant_id": _OPTIONAL_ID,
                "env_id": _OPTIONAL_ID,
                "user_id": _OPTIONAL_ID,
                "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
                "max_rounds": {"type": "integer", "minimum": 1, "maximum": 2},
                "retrieval_mode": {"type": "string", "enum": ["bm25", "fulltext"]},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        timeout_ms=5000,
    ),
    ToolSpec(
        "graph.query", "1.0.0", "READ", GENERIC_READ_ROLES,
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "tenant_id": _OPTIONAL_ID,
                "env_id": _OPTIONAL_ID,
                "user_id": _OPTIONAL_ID,
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        timeout_ms=2000,
    ),
)

_GRAPH_DESCRIPTION = (
    "Scoped read-only NL2Cypher graph query (fixed templates, <=3 hops, same READY snapshot); "
    "returns GRAPH_NOT_READY when the projection is not ready."
)


def tool_schema_hash(spec: ToolSpec) -> str:
    """Deterministic digest of one MCP tool's externally visible contract."""
    payload = {
        "name": spec.tool_name,
        "version": spec.version,
        "kind": spec.kind,
        "allowed_roles": list(spec.allowed_roles),
        "schema": spec.schema,
        "timeout_ms": int(spec.timeout_ms),
    }
    return sha256_hex(canonical_json(payload))


def mcp_tool_schema_hashes() -> dict[str, str]:
    return {spec.tool_name: tool_schema_hash(spec) for spec in MCP_TOOL_SPECS}


class MCPServer:
    """MCP is a transport, not an authorization boundary: server re-checks identity and scope."""

    ENDPOINT_ID = "MCP-000001"
    ENDPOINT_NAME = "asa-analysis-mcp"
    ENDPOINT_URL = "http://127.0.0.1:8020/mcp"

    def __init__(
        self, database: str | None = None, *,
        knowledge: KnowledgeService | None = None,
        nl2cypher: NL2CypherService | None = None,
    ):
        self.database = database
        self.knowledge = knowledge or KnowledgeService(database=database)
        self.nl2cypher = nl2cypher or NL2CypherService(database=database)
        self.registry = ToolRegistry(database=database)
        self.registry.sync_specs(MCP_TOOL_SPECS)
        self.gateway = ToolGateway(
            self.registry,
            {
                "knowledge.search": self._knowledge_search,
                "graph.query": self._graph_query,
            },
            audit_database=database,
        )

    @staticmethod
    def _assert_identity(ctx: ToolContext, args: dict[str, Any]) -> None:
        for field in ("tenant_id", "env_id", "user_id"):
            claimed = args.get(field)
            actual = getattr(ctx, field)
            if claimed is not None and str(claimed) != str(actual):
                raise AppError(ErrorCode.FORBIDDEN, f"cross-scope MCP call denied for {field}")
        if not ctx.tenant_id or not ctx.env_id or not ctx.user_id:
            raise AppError(ErrorCode.FORBIDDEN, "MCP call requires tenant/env/user identity")

    def _assert_schema_synced(self, ctx: ToolContext, tool_name: str) -> None:
        """Reject calls when the registered endpoint contract drifted from current MCP_TOOL_SPECS."""
        current = mcp_tool_schema_hashes()
        conn = business_connect("intel", self.database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tools_json FROM mcp_endpoints WHERE name=%s",
                    (self.ENDPOINT_NAME,),
                )
                row = cur.fetchone()
                if row is None:
                    return
                tools_json = row["tools_json"]
                if isinstance(tools_json, str):
                    tools_json = json.loads(tools_json)
                registered = {
                    str(t.get("name")): t.get("schema_hash")
                    for t in (tools_json.get("tools") or [])
                }
                expected = current.get(tool_name)
                if registered.get(tool_name) != expected:
                    detail = {
                        "error_code": ErrorCode.MCP_SCHEMA_CHANGED.value,
                        "tool": tool_name,
                        "registered_hash": str(registered.get(tool_name) or "")[:64],
                        "current_hash": str(expected or "")[:64],
                        "reason": "tool_schema_or_version_drift",
                    }
                    cur.execute(
                        "INSERT INTO audit_log (at, actor, role_code, action, target, detail_json, trace_id) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (
                            now_db().replace(tzinfo=None), (ctx.user_id or "mcp")[:48], "A02",
                            "mcp_schema_changed", tool_name[:120],
                            canonical_json(detail), ctx.trace_id or None,
                        ),
                    )
                    raise AppError(
                        ErrorCode.MCP_SCHEMA_CHANGED,
                        "MCP tool schema changed since endpoint registration; re-register endpoint",
                    )
        finally:
            conn.close()

    def _knowledge_search(self, ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        self._assert_identity(ctx, args)
        as_of = ctx.as_of or now_db().isoformat()
        scope_shops = ctx.metadata.get("scope_shops")
        hits = self.knowledge.search(
            str(args["query"]),
            tenant_id=ctx.tenant_id,
            env_id=ctx.env_id,
            as_of=as_of,
            role_code=ctx.role_code,
            user_id=ctx.user_id,
            scope_warehouses=ctx.scope_warehouses or None,
            scope_shops=tuple(scope_shops) if scope_shops else None,
            scope_customers=ctx.scope_customers or None,
            top_k=int(args.get("top_k") or 5),
            retrieval_mode=args.get("retrieval_mode"),
        )
        citations = tuple(str(h.get("citation") or h.get("chunk_id")) for h in hits)
        return ToolOutput(
            result={"hits": hits, "count": len(hits), "tenant_id": ctx.tenant_id, "env_id": ctx.env_id},
            citations=citations,
        )

    def _graph_query(self, ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        self._assert_identity(ctx, args)
        snap = current_graph_snapshot(ctx.tenant_id, ctx.env_id, database=self.database)
        if not snap:
            return ToolOutput(result={
                "status": "GRAPH_NOT_READY",
                "error_code": "GRAPH_NOT_READY",
                "graph_ready": False,
                "rows": [],
                "paths": [],
                "citations": [],
                "message": "graph projection is not ready for current tenant/env snapshot",
            })
        qctx = GraphQueryContext(
            tenant_id=ctx.tenant_id,
            env_id=ctx.env_id,
            snapshot_id=str(snap["snapshot_id"]),
            allowed_warehouses=tuple(ctx.scope_warehouses) if ctx.scope_warehouses else None,
            user_id=ctx.user_id,
            trace_id=ctx.trace_id,
            limit=10,
        )
        data = self.nl2cypher.run(str(args["query"]), qctx)
        status = data.get("status")
        if status == "EXECUTED":
            citations = tuple(str(c) for c in (data.get("citations") or []))
            rows = data.get("rows") or data.get("paths") or []
            return ToolOutput(
                result={
                    "status": "EXECUTED",
                    "graph_ready": True,
                    "rows": rows,
                    "paths": rows,
                    "plan": data.get("plan"),
                    "lineage": data.get("lineage") or {},
                    "truncated": bool(data.get("truncated")),
                    "snapshot_id": qctx.snapshot_id,
                    "tenant_id": ctx.tenant_id,
                    "env_id": ctx.env_id,
                    "elapsed_ms": data.get("elapsed_ms"),
                    "citations": list(citations),
                },
                citations=citations,
            )
        code = str(data.get("error_code") or "TOOL_EXECUTION_FAILED")
        if code == ErrorCode.GRAPH_NOT_READY.value:
            return ToolOutput(result={
                "status": "GRAPH_NOT_READY",
                "error_code": "GRAPH_NOT_READY",
                "graph_ready": False,
                "rows": [],
                "paths": [],
                "citations": [],
                "message": "graph projection is not ready for current tenant/env snapshot",
            })
        try:
            err_code = ErrorCode(code)
        except ValueError:
            err_code = ErrorCode.TOOL_EXECUTION_FAILED
        message = str(data.get("error") or "graph query rejected")
        if err_code == ErrorCode.INTERNAL_ERROR or status == "ERROR":
            err_code = ErrorCode.TOOL_EXECUTION_FAILED
            message = "graph query failed"
        raise AppError(err_code, message[:300])

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.tool_name,
                "version": spec.version,
                "schema_hash": tool_schema_hash(spec),
                "description": (
                    "Scoped knowledge retrieval (tenant/env/user/shop/warehouse enforced server-side)."
                    if spec.tool_name == "knowledge.search"
                    else _GRAPH_DESCRIPTION
                ),
                "inputSchema": spec.schema,
            }
            for spec in MCP_TOOL_SPECS
        ]

    def call(self, tool_name: str, args: dict[str, Any], *, ctx: ToolContext) -> ToolResult:
        self._assert_schema_synced(ctx, tool_name)
        return self.gateway.invoke(ctx, tool_name, args)

    def register_endpoint(self) -> dict[str, Any]:
        tools_payload = {
            "tools": self.list_tools(),
            "transport": "mcp-read-only",
            "status": "ACTIVE",
            "schema_version": "mcp-schema-v1",
        }
        now = now_db()
        conn = business_connect("intel", self.database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO mcp_endpoints (endpoint_id, name, url, tools_json, status, created_at) "
                    "VALUES (%s,%s,%s,%s,'ACTIVE',%s) "
                    "ON DUPLICATE KEY UPDATE url=VALUES(url), tools_json=VALUES(tools_json), status='ACTIVE'",
                    (self.ENDPOINT_ID, self.ENDPOINT_NAME, self.ENDPOINT_URL,
                     canonical_json(tools_payload), now),
                )
                cur.execute("SELECT * FROM mcp_endpoints WHERE name=%s", (self.ENDPOINT_NAME,))
                row = cur.fetchone()
                out = dict(row)
                if isinstance(out.get("tools_json"), str):
                    out["tools_json"] = json.loads(out["tools_json"])
                return out
        finally:
            conn.close()
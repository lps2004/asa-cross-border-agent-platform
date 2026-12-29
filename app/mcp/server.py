# -*- coding: utf-8 -*-
"""M6 read-only MCP server exposing knowledge.search and graph.query placeholder via ToolGateway."""
from __future__ import annotations

import json
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, now_db
from app.knowledge import KnowledgeService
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


class MCPServer:
    """MCP is a transport, not an authorization boundary: server re-checks identity and scope."""

    ENDPOINT_ID = "MCP-000001"
    ENDPOINT_NAME = "asa-analysis-mcp"
    ENDPOINT_URL = "http://127.0.0.1:8020/mcp"

    def __init__(self, database: str | None = None, *, knowledge: KnowledgeService | None = None):
        self.database = database
        self.knowledge = knowledge or KnowledgeService(database=database)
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
        # M8 owns graph projection; M6 returns an explicit placeholder and never fabricates rows.
        return ToolOutput(result={
            "status": "GRAPH_NOT_READY",
            "error_code": "GRAPH_NOT_READY",
            "graph_ready": False,
            "rows": [],
            "message": "graph projection is not ready in M6; reserved for M8",
        })

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.tool_name,
                "version": spec.version,
                "description": (
                    "Scoped knowledge retrieval (tenant/env/user/shop/warehouse enforced server-side)."
                    if spec.tool_name == "knowledge.search"
                    else "Graph query placeholder; returns GRAPH_NOT_READY until M8 graph projection."
                ),
                "inputSchema": spec.schema,
            }
            for spec in MCP_TOOL_SPECS
        ]

    def call(self, tool_name: str, args: dict[str, Any], *, ctx: ToolContext) -> ToolResult:
        return self.gateway.invoke(ctx, tool_name, args)

    def register_endpoint(self) -> dict[str, Any]:
        tools_payload = {
            "tools": self.list_tools(),
            "transport": "mcp-read-only",
            "status": "ACTIVE",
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
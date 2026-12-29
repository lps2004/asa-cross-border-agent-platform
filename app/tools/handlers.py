# -*- coding: utf-8 -*-
"""M2 tool handlers bound to domain services (supply, trade, knowledge, NL2SQL)."""
from __future__ import annotations

import os
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.graph.projection import current_snapshot as current_graph_snapshot
from app.knowledge import KnowledgeService
from app.query.nl2cypher import NL2CypherService, QueryContext as GraphQueryContext
from app.query.nl2sql import NL2SQLService, QueryContext as SQLQueryContext
from app.tools.gateway import Handler
from app.tools.models import ToolContext, ToolOutput, canonical_role
from services.supply.service import SupplyService
from services.trade.service import TradeService

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"


def _ctx_as_of(ctx: ToolContext) -> str:
    return ctx.as_of or os.environ.get("ASA_AS_OF", DEFAULT_AS_OF)


def _require_warehouse(ctx: ToolContext, warehouse_id: str) -> None:
    if warehouse_id not in set(ctx.scope_warehouses or ()):
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"warehouse {warehouse_id} not found in caller scope")


def build_default_handlers(
    *,
    supply: SupplyService | None = None,
    trade: TradeService | None = None,
    knowledge: KnowledgeService | None = None,
    nl2sql: NL2SQLService | None = None,
    nl2cypher: NL2CypherService | None = None,
) -> dict[str, Handler]:
    supply_svc = supply or SupplyService()
    trade_svc = trade or TradeService()
    knowledge_svc = knowledge or KnowledgeService()
    nl2sql_svc = nl2sql or NL2SQLService()
    nl2cypher_svc = nl2cypher or NL2CypherService()

    def get_supply_snapshot(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        data = supply_svc.get_snapshot(
            args["warehouse_id"], as_of=_ctx_as_of(ctx), sku_ids=args.get("sku_ids"),
        )
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def forecast_demand(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        data = supply_svc.forecast_demand(
            args["warehouse_id"], args["sku_id"],
            horizon_days=args.get("horizon_days"), as_of=_ctx_as_of(ctx),
        )
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def plan_replenishment(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        data = supply_svc.plan_replenishment(
            args["warehouse_id"], sku_ids=args.get("sku_ids"), as_of=_ctx_as_of(ctx),
        )
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def get_order(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        data = trade_svc.get_order(args["order_no"], ctx.user_id, as_of=_ctx_as_of(ctx))
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def evaluate_refund_policy(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        items = args.get("items")
        if items is None and args.get("item_id") is not None:
            items = [{"item_id": args["item_id"], "qty": args.get("qty", 1)}]
        if items is None:
            order = trade_svc.get_order(args["order_no"], ctx.user_id, as_of=_ctx_as_of(ctx))
            items = [
                {"item_id": it["item_id"], "qty": max(0, int(it["qty"]) - int(it["returned_qty"]))}
                for it in order["items"]
                if int(it["qty"]) - int(it["returned_qty"]) > 0
            ]
        data = trade_svc.evaluate_refund_policy(
            args["order_no"], ctx.user_id, args["reason_code"], items, as_of=_ctx_as_of(ctx),
        )
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def calculate_refund(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        data = trade_svc.calculate_refund(
            args["order_no"], ctx.user_id, args["reason_code"], args["items"], as_of=_ctx_as_of(ctx),
        )
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def search_knowledge(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        hits = knowledge_svc.search(
            args["query"],
            tenant_id=ctx.tenant_id,
            env_id=ctx.env_id,
            as_of=_ctx_as_of(ctx),
            role_code=canonical_role(ctx.role_code),
            user_id=ctx.user_id or None,
            scope_warehouses=ctx.scope_warehouses,
            top_k=int(args.get("top_k", 5)),
        )
        return ToolOutput(
            result={"hits": hits, "count": len(hits)},
            citations=tuple(h["citation"] for h in hits),
        )

    def agentic_retrieve(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        data = knowledge_svc.agentic_retrieve(
            args["query"],
            tenant_id=ctx.tenant_id,
            env_id=ctx.env_id,
            as_of=_ctx_as_of(ctx),
            role_code=canonical_role(ctx.role_code),
            user_id=ctx.user_id or None,
            scope_warehouses=ctx.scope_warehouses,
            top_k=int(args.get("top_k", 5)),
            max_rounds=int(args.get("max_rounds", 2)),
        )
        return ToolOutput(
            result=data,
            citations=tuple(h["citation"] for h in data.get("hits", [])),
        )

    def nl2sql_tool(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        snapshot_id = args.get("snapshot_id") or ctx.metadata.get("snapshot_id")
        result = nl2sql_svc.execute(
            args["question"],
            SQLQueryContext(
                tenant_id=ctx.tenant_id, env_id=ctx.env_id,
                snapshot_id=snapshot_id, role_code=canonical_role(ctx.role_code),
            ),
        )
        data = result.to_dict()
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    def nl2cypher_tool(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        snapshot_id = ctx.metadata.get("snapshot_id")
        if not snapshot_id:
            snap = current_graph_snapshot(ctx.tenant_id, ctx.env_id, database=nl2cypher_svc.database)
            snapshot_id = snap["snapshot_id"] if snap else ""
        data = nl2cypher_svc.run(
            args["question"],
            GraphQueryContext(
                tenant_id=ctx.tenant_id, env_id=ctx.env_id, snapshot_id=snapshot_id,
                allowed_warehouses=tuple(ctx.scope_warehouses) if ctx.scope_warehouses else None,
                user_id=ctx.user_id, trace_id=ctx.trace_id,
                analysis_id=ctx.metadata.get("analysis_id"),
                limit=int(ctx.metadata.get("graph_limit", 10)),
            ),
        )
        if data.get("status") != "EXECUTED":
            code = data.get("error_code") or "TOOL_EXECUTION_FAILED"
            try:
                err_code = ErrorCode(code)
            except ValueError:
                err_code = ErrorCode.TOOL_EXECUTION_FAILED
            raise AppError(err_code, data.get("error") or "graph query rejected")
        citations = tuple(data.pop("citations", []))
        return ToolOutput(result=data, citations=citations)

    return {
        "get_supply_snapshot": get_supply_snapshot,
        "forecast_demand": forecast_demand,
        "plan_replenishment": plan_replenishment,
        "get_order": get_order,
        "evaluate_refund_policy": evaluate_refund_policy,
        "calculate_refund": calculate_refund,
        "search_knowledge": search_knowledge,
        "agentic_retrieve": agentic_retrieve,
        "nl2sql": nl2sql_tool,
        "nl2cypher": nl2cypher_tool,
    }
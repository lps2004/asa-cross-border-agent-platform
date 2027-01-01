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
from services.operations.service import OperationsService
from services.supply.procurement import ProcurementFulfillmentService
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
    procurement: ProcurementFulfillmentService | None = None,
    operations: OperationsService | None = None,
) -> dict[str, Handler]:
    supply_svc = supply or SupplyService()
    trade_svc = trade or TradeService()
    knowledge_svc = knowledge or KnowledgeService()
    nl2sql_svc = nl2sql or NL2SQLService()
    nl2cypher_svc = nl2cypher or NL2CypherService()
    procurement_svc = procurement or ProcurementFulfillmentService(
        database=getattr(supply_svc, "database", None),
    )
    operations_svc = operations or OperationsService(
        supply_database=getattr(supply_svc, "database", None),
        trade_database=getattr(trade_svc, "database", None),
    )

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

    def _compact_plan_line(line: dict[str, Any]) -> dict[str, Any]:
        return {
            "sku_id": line.get("sku_id"),
            "supplier_id": line.get("supplier_id"),
            "classification": line.get("classification"),
            "suggested_qty": int(line.get("suggested_qty") or 0),
            "transport": line.get("transport"),
            "est_cost_cents": int(line.get("est_cost_cents") or 0),
            "arrival_date": line.get("arrival_date"),
            "latest_order_date": line.get("latest_order_date"),
            "order_urgent": bool(line.get("order_urgent")),
            "stockout_date": line.get("stockout_date"),
            "arrival_after_stockout": bool(line.get("arrival_after_stockout")),
            "supply_blocked": bool(line.get("supply_blocked")),
            "block_reasons": list(line.get("block_reasons") or []),
            "available_now": int(line.get("available_now") or 0),
            "sellable_qty": int(line.get("sellable_qty") or 0),
        }

    def replenishment_workbench(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        data = supply_svc.replenishment_workbench(
            args["warehouse_id"], sku_ids=args.get("sku_ids"), as_of=_ctx_as_of(ctx),
        )
        citations = tuple(str(c) for c in (data.get("citations") or []))
        result = {
            "policy_version": data.get("policy_version"),
            "plan_calc_id": data.get("plan_calc_id"),
            "as_of": data.get("as_of"),
            "warehouse_id": data.get("warehouse_id"),
            "snapshot_version": int(data.get("snapshot_version") or 0),
            "snapshot_hash": str(data.get("snapshot_hash") or ""),
            "summary": dict(data.get("summary") or {}),
            "total_cost_cents": int(data.get("total_cost_cents") or 0),
            "budget_cents": int(data.get("budget_cents") or 0),
            "budget_ok": bool(data.get("budget_ok")),
            "budget_exceeded": bool(data.get("budget_exceeded")),
            "no_replenish_needed": bool(data.get("no_replenish_needed")),
            "error_code": data.get("error_code"),
            "suggestions": [_compact_plan_line(line) for line in (data.get("suggestions") or [])],
            "lines": [_compact_plan_line(line) for line in (data.get("lines") or [])],
        }
        return ToolOutput(result=result, citations=citations)

    def procurement_overview(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        data = procurement_svc.overview(args["warehouse_id"], as_of=_ctx_as_of(ctx))
        citations = tuple(str(c) for c in (data.get("citations") or []))
        suppliers = [{
            "supplier_id": s.get("supplier_id"),
            "supplier_name": s.get("supplier_name"),
            "status": s.get("status"),
            "score": s.get("score"),
            "on_time_rate_bps": s.get("on_time_rate_bps"),
            "sample_size": int(s.get("sample_size") or 0),
            "min_sample": int(s.get("min_sample") or 0),
            "overdue_po_count": int(s.get("overdue_po_count") or 0),
            "qc_exception_po_count": int(s.get("qc_exception_po_count") or 0),
            "qty_discrepancy_po_count": int(s.get("qty_discrepancy_po_count") or 0),
            "open_po_count": int(s.get("open_po_count") or 0),
            "window_days": int(s.get("window_days") or 0),
            "message": s.get("message"),
        } for s in (data.get("suppliers") or [])]
        orders = [{
            "po_no": o.get("po_no"),
            "supplier_id": o.get("supplier_id"),
            "status": o.get("status"),
            "is_overdue": bool(o.get("is_overdue")),
            "overdue_days": int(o.get("overdue_days") or 0),
            "qc_exception": bool(o.get("qc_exception")),
            "qc_exception_reasons": list(o.get("qc_exception_reasons") or []),
            "has_qty_discrepancy": bool(o.get("has_qty_discrepancy")),
            "qty_discrepancy_reasons": list(o.get("qty_discrepancy_reasons") or []),
            "ordered_qty": int(o.get("ordered_qty") or 0),
            "received_qty": int(o.get("received_qty") or 0),
            "expected_arrival_date": o.get("expected_arrival_date"),
        } for o in (data.get("orders") or [])]
        result = {
            "warehouse_id": data.get("warehouse_id"),
            "warehouse_name": data.get("warehouse_name"),
            "as_of": data.get("as_of"),
            "snapshot_version": int(data.get("snapshot_version") or 0),
            "snapshot_hash": str(data.get("snapshot_hash") or ""),
            "scorecard_window_days": int(data.get("scorecard_window_days") or 0),
            "scorecard_min_sample": int(data.get("scorecard_min_sample") or 0),
            "summary": dict(data.get("summary") or {}),
            "suppliers": suppliers,
            "orders": orders,
        }
        return ToolOutput(result=result, citations=citations)

    def operations_overview(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        window_days = int(args.get("window_days", 30))
        data = operations_svc.overview(args["warehouse_id"], window_days=window_days)
        citations = tuple(str(c) for c in (data.get("citations") or []))
        products = []
        for p in (data.get("products") or [])[:50]:
            products.append({
                "sku_id": p.get("sku_id"),
                "title": p.get("title"),
                "category": p.get("category"),
                "supplier_id": p.get("supplier_id"),
                "unit_cost_cents": p.get("unit_cost_cents"),
                "units_sold": int(p.get("units_sold") or 0),
                "returned_units": int(p.get("returned_units") or 0),
                "return_rate_bps": p.get("return_rate_bps"),
                "net_goods_revenue_cents": int(p.get("net_goods_revenue_cents") or 0),
                "estimated_goods_cost_cents": p.get("estimated_goods_cost_cents"),
                "estimated_gross_margin_cents": p.get("estimated_gross_margin_cents"),
                "estimated_gross_margin_rate_bps": p.get("estimated_gross_margin_rate_bps"),
                "on_hand_qty": int(p.get("on_hand_qty") or 0),
                "reserved_qty": int(p.get("reserved_qty") or 0),
                "in_transit_qty": int(p.get("in_transit_qty") or 0),
                "available_qty": int(p.get("available_qty") or 0),
                "data_gaps": list(p.get("data_gaps") or []),
            })
        all_products = list(data.get("products") or [])
        result = {
            "warehouse_id": data.get("warehouse_id"),
            "warehouse_name": data.get("warehouse_name"),
            "as_of": data.get("as_of"),
            "snapshot_version": int(data.get("snapshot_version") or 0),
            "snapshot_hash": str(data.get("snapshot_hash") or ""),
            "window_days": int(data.get("window_days") or 0),
            "data_freshness": dict(data.get("data_freshness") or {}),
            "summary": dict(data.get("summary") or {}),
            "products": products,
            "products_total": len(all_products),
            "products_truncated": len(all_products) > len(products),
            "unmapped_line_count": int(data.get("unmapped_line_count") or 0),
            "unmapped_revenue_cents": int(data.get("unmapped_revenue_cents") or 0),
            "missing_cost_sku_ids": list(data.get("missing_cost_sku_ids") or []),
            "data_gaps": list(data.get("data_gaps") or []),
            "assumptions": list(data.get("assumptions") or []),
        }
        return ToolOutput(result=result, citations=citations)

    def selection_candidates(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        window_days = int(args.get("window_days", 30))
        data = operations_svc.selection(
            args["warehouse_id"],
            tenant_id=ctx.tenant_id,
            env_id=ctx.env_id,
            window_days=window_days,
        )
        citations = tuple(str(c) for c in (data.get("citations") or []))
        compact_candidates = []
        for c in data.get("candidates") or []:
            compact_candidates.append({
                "offer_id": c.get("offer_id"),
                "matched_sku_id": c.get("matched_sku_id"),
                "title": str(c.get("title") or ""),
                "category": str(c.get("category") or ""),
                "platform_label": str(c.get("platform_label") or ""),
                "competitor_name": str(c.get("competitor_name") or ""),
                "price_cents": int(c.get("price_cents") or 0),
                "currency": str(c.get("currency") or ""),
                "rating": c.get("rating"),
                "review_count": c.get("review_count"),
                "recommendation": c.get("recommendation"),
                "score_total": c.get("score_total"),
                "score_breakdown": dict(c.get("score_breakdown") or {}),
                "missing_dimensions": list(c.get("missing_dimensions") or []),
                "margin_rate_bps": c.get("margin_rate_bps"),
                "data_gaps": list(c.get("data_gaps") or []),
                "reasons": list(c.get("reasons") or []),
                "citations": list(c.get("citations") or []),
                "source_ref": str(c.get("source_ref") or ""),
                "data_origin": str(c.get("data_origin") or ""),
                "collected_at": str(c.get("collected_at") or ""),
            })
        result = {
            "warehouse_id": data.get("warehouse_id"),
            "window_days": int(data.get("window_days") or 0),
            "policy_version": data.get("policy_version"),
            "weights": dict(data.get("weights") or {}),
            "snapshot": dict(data.get("snapshot") or {}),
            "summary": dict(data.get("summary") or {}),
            "candidates": compact_candidates,
            "data_freshness": dict(data.get("data_freshness") or {}),
            "assumptions": list(data.get("assumptions") or []),
        }
        return ToolOutput(result=result, citations=citations)

    def competitor_diff(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        _require_warehouse(ctx, args["warehouse_id"])
        window_days = int(args.get("window_days", 30))
        data = operations_svc.competitor_diff(
            args["warehouse_id"],
            tenant_id=ctx.tenant_id,
            env_id=ctx.env_id,
            window_days=window_days,
        )
        citations = tuple(str(c) for c in (data.get("citations") or []))
        compact_rows = []
        for row in data.get("rows") or []:
            price_cmp = dict(row.get("price_comparison") or {})
            review_cmp = dict(row.get("review_comparison") or {})
            selling_cmp = dict(row.get("selling_point_comparison") or {})
            compact_rows.append({
                "sku_id": row.get("sku_id"),
                "product_title": row.get("product_title"),
                "own_reference_price_cents": row.get("own_reference_price_cents"),
                "own_reference_price_basis": row.get("own_reference_price_basis"),
                "own_margin_rate_bps": row.get("own_margin_rate_bps"),
                "positioning": row.get("positioning"),
                "confirmed_offer_count": row.get("confirmed_offer_count"),
                "pending_offer_count": row.get("pending_offer_count"),
                "confirmed_offer_ids": [o.get("offer_id") for o in row.get("confirmed_offers") or []],
                "pending_offer_ids": [o.get("offer_id") for o in row.get("pending_match_offers") or []],
                "price_comparison": {
                    "status": price_cmp.get("status"),
                    "lowest_price_cents": price_cmp.get("lowest_price_cents"),
                    "lowest_price_offer_id": price_cmp.get("lowest_price_offer_id"),
                    "median_price_cents": price_cmp.get("median_price_cents"),
                    "highest_price_cents": price_cmp.get("highest_price_cents"),
                    "own_vs_lowest_bps": price_cmp.get("own_vs_lowest_bps"),
                    "own_vs_median_bps": price_cmp.get("own_vs_median_bps"),
                    "positioning": price_cmp.get("positioning"),
                },
                "review_comparison": {
                    "status": review_cmp.get("status"),
                    "max_rating": review_cmp.get("max_rating"),
                    "max_review_count": review_cmp.get("max_review_count"),
                    "total_review_count": review_cmp.get("total_review_count"),
                    "own_rating_available": review_cmp.get("own_rating_available"),
                },
                "selling_point_comparison": {
                    "status": selling_cmp.get("status"),
                    "common_points": list(selling_cmp.get("common_points") or []),
                    "unique_to_own": list(selling_cmp.get("unique_to_own") or []),
                    "competitor_exclusive_points": [
                        p.get("point") for p in (selling_cmp.get("competitor_exclusive_points") or [])
                    ],
                },
                "suggestions": [
                    {
                        "code": s.get("code"),
                        "priority": s.get("priority"),
                        "title": s.get("title"),
                        "detail": str(s.get("detail") or ""),
                        "requires_manual_confirmation": bool(s.get("requires_manual_confirmation")),
                    }
                    for s in row.get("suggestions") or []
                ],
            })
        queue = [
            {
                "offer_id": q.get("offer_id"),
                "title": q.get("title"),
                "competitor_name": q.get("competitor_name"),
                "platform_label": q.get("platform_label"),
                "matched_sku_id": q.get("matched_sku_id"),
                "match_confidence": q.get("match_confidence"),
                "threshold": q.get("threshold"),
                "price_cents": q.get("price_cents"),
                "currency": q.get("currency"),
                "reason_code": q.get("reason_code"),
                "confirmation_required": bool(q.get("confirmation_required")),
            }
            for q in data.get("manual_confirmation_queue") or []
        ]
        unmatched = [
            {
                "offer_id": u.get("offer_id"),
                "title": u.get("title"),
                "competitor_name": u.get("competitor_name"),
                "matched_sku_id": u.get("matched_sku_id"),
                "price_cents": u.get("price_cents"),
                "reason": u.get("reason"),
            }
            for u in data.get("unmatched_offers") or []
        ]
        result = {
            "warehouse_id": data.get("warehouse_id"),
            "window_days": int(data.get("window_days") or 0),
            "policy_version": data.get("policy_version"),
            "match_confidence_threshold": data.get("match_confidence_threshold"),
            "snapshot": dict(data.get("snapshot") or {}),
            "summary": dict(data.get("summary") or {}),
            "rows": compact_rows,
            "manual_confirmation_queue": queue,
            "unmatched_offers": unmatched,
            "data_freshness": dict(data.get("data_freshness") or {}),
            "manual_confirmation_required": True,
        }
        return ToolOutput(result=result, citations=citations)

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
        "replenishment_workbench": replenishment_workbench,
        "procurement_overview": procurement_overview,
        "operations_overview": operations_overview,
        "selection_candidates": selection_candidates,
        "competitor_diff": competitor_diff,
        "get_order": get_order,
        "evaluate_refund_policy": evaluate_refund_policy,
        "calculate_refund": calculate_refund,
        "search_knowledge": search_knowledge,
        "agentic_retrieve": agentic_retrieve,
        "nl2sql": nl2sql_tool,
        "nl2cypher": nl2cypher_tool,
    }
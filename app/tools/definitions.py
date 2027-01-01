# -*- coding: utf-8 -*-
"""M2 Tool Registry definitions (whitelist per docs/03 §7; M3/M4 add handlers for future tools)."""
from __future__ import annotations

from typing import Any

from app.tools.models import ToolSpec

SUPPLY_READ_ROLES = ("A01", "A02", "A03", "A07", "A08")
AFTERSALES_READ_ROLES = ("A01", "A02", "E01", "A07", "A08")
GENERIC_READ_ROLES = ("A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "E01")
WRITE_ROLES = ("X01",)


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_REFUND_REASON = {"type": "string", "enum": ["no_reason", "quality", "damaged", "wrong_item"]}
_REFUND_ITEMS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 100,
    "items": _obj(
        {"item_id": {"type": "integer", "minimum": 1}, "qty": {"type": "integer", "minimum": 1}},
        ["item_id", "qty"],
    ),
}
_ORDER_NO = {"type": "string", "minLength": 3, "maxLength": 48, "pattern": "^SO-[A-Za-z0-9-]+$"}
_WAREHOUSE_ID = {"type": "string", "minLength": 1, "maxLength": 48, "pattern": "^WH-[A-Za-z0-9-]+$"}
_SKU_ID = {"type": "string", "minLength": 1, "maxLength": 48, "pattern": "^SKU-[A-Za-z0-9-]+$"}


CORE_TOOL_SPECS: tuple[ToolSpec, ...] = (
    # --- Supply read tools ---
    ToolSpec("get_supply_snapshot", "1.0.0", "READ", SUPPLY_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "sku_ids": {"type": "array", "maxItems": 100, "uniqueItems": True, "items": _SKU_ID},
    }, ["warehouse_id"])),
    ToolSpec("forecast_demand", "1.0.0", "READ", SUPPLY_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "sku_id": _SKU_ID,
        "horizon_days": {"type": "integer", "minimum": 1, "maximum": 60},
    }, ["warehouse_id", "sku_id"])),
    ToolSpec("plan_replenishment", "1.0.0", "READ", SUPPLY_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "sku_ids": {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True, "items": _SKU_ID},
    }, ["warehouse_id"])),
    ToolSpec("replenishment_workbench", "1.0.0", "READ", SUPPLY_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "sku_ids": {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True, "items": _SKU_ID},
    }, ["warehouse_id"])),
    ToolSpec("procurement_overview", "1.0.0", "READ", SUPPLY_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
    }, ["warehouse_id"])),
    ToolSpec("operations_overview", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    }, ["warehouse_id"])),
    ToolSpec("selection_candidates", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    }, ["warehouse_id"])),
    ToolSpec("competitor_diff", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    }, ["warehouse_id"])),
    # --- After-sales read tools ---
    ToolSpec("get_order", "1.0.0", "READ", AFTERSALES_READ_ROLES, _obj({"order_no": _ORDER_NO}, ["order_no"])),
    ToolSpec("evaluate_refund_policy", "1.0.0", "READ", AFTERSALES_READ_ROLES, _obj({
        "order_no": _ORDER_NO,
        "reason_code": _REFUND_REASON,
        "item_id": {"type": "integer", "minimum": 1},
        "qty": {"type": "integer", "minimum": 1, "maximum": 999},
        "items": _REFUND_ITEMS,
    }, ["order_no", "reason_code"])),
    ToolSpec("calculate_refund", "1.0.0", "READ", AFTERSALES_READ_ROLES, _obj({
        "order_no": _ORDER_NO,
        "reason_code": _REFUND_REASON,
        "items": _REFUND_ITEMS,
    }, ["order_no", "reason_code", "items"])),
    # --- Generic read tools ---
    ToolSpec("read_metrics", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "snapshot_id": {"type": "string", "minLength": 3, "maxLength": 24},
        "metric_keys": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 1}},
    }, ["snapshot_id"])),
    ToolSpec("read_evidence", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "evidence_ids": {"type": "array", "minItems": 1, "maxItems": 50, "items": {"type": "string", "minLength": 1}},
    }, ["evidence_ids"])),
    ToolSpec("search_knowledge", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "query": {"type": "string", "minLength": 1, "maxLength": 500},
        "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
    }, ["query"])),
    ToolSpec("nl2sql", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "question": {"type": "string", "minLength": 1, "maxLength": 500},
        "snapshot_id": {"type": "string", "minLength": 3, "maxLength": 24},
    }, ["question"])),
    ToolSpec("nl2cypher", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "question": {"type": "string", "minLength": 1, "maxLength": 500},
    }, ["question"])),
    ToolSpec("agentic_retrieve", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "query": {"type": "string", "minLength": 1, "maxLength": 500},
        "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
        "max_rounds": {"type": "integer", "minimum": 1, "maximum": 2},
    }, ["query"])),
    ToolSpec("compare_scenarios", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "scenario_ids": {"type": "array", "minItems": 1, "maxItems": 10, "items": {"type": "string", "minLength": 1}},
    }, ["scenario_ids"])),
    ToolSpec("memory_read", "1.0.0", "READ", GENERIC_READ_ROLES, _obj({
        "keys": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "string", "minLength": 1}},
    }, ["keys"])),
    # --- Orchestration tools ---
    ToolSpec("delegate_task", "1.0.0", "ORCHESTRATION", ("A01",), _obj({
        "agent_role": {"type": "string", "enum": ["supply_specialist", "aftersales_specialist", "reviewer"]},
        "task": {"type": "string", "minLength": 1, "maxLength": 1000},
    }, ["agent_role", "task"])),
    ToolSpec("load_skill", "1.0.0", "ORCHESTRATION", ("A01", "A02", "A03", "A07", "E01"), _obj({
        "skill_name": {"type": "string", "minLength": 1, "maxLength": 80},
    }, ["skill_name"])),
    ToolSpec("get_change_status", "1.0.0", "ORCHESTRATION", ("A01", "A02", "A03", "A07", "A08", "E01", "X01"), _obj({
        "change_id": {"type": "string", "minLength": 3, "maxLength": 24},
    }, ["change_id"])),
    ToolSpec("transfer_to_human", "1.0.0", "ORCHESTRATION", ("A01", "A02", "A03", "A07", "E01"), _obj({
        "reason": {"type": "string", "minLength": 1, "maxLength": 500},
    }, ["reason"])),
    # --- Controlled write tools: executor X01 only; approval is HTTP API, never an agent tool ---
    ToolSpec("stage_replenishment", "1.0.0", "WRITE", WRITE_ROLES, _obj({
        "warehouse_id": _WAREHOUSE_ID,
        "sku_ids": {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True, "items": _SKU_ID},
        "plan_calc_id": {"type": "string", "minLength": 3, "maxLength": 24},
    }, ["warehouse_id", "sku_ids"]), timeout_ms=15000),
    ToolSpec("stage_refund_change", "1.0.0", "WRITE", WRITE_ROLES, _obj({
        "order_no": _ORDER_NO,
        "reason_code": _REFUND_REASON,
        "items": _REFUND_ITEMS,
        "calc_id": {"type": "string", "minLength": 3, "maxLength": 24},
        "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 80},
    }, ["order_no", "reason_code", "items", "idempotency_key"]), timeout_ms=15000),
    ToolSpec("stage_address_change", "1.0.0", "WRITE", WRITE_ROLES, _obj({
        "order_no": _ORDER_NO,
        "new_address": {"type": "object"},
        "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 80},
    }, ["order_no", "new_address", "idempotency_key"]), timeout_ms=15000),
    ToolSpec("stage_internal_ticket", "1.0.0", "WRITE", WRITE_ROLES, _obj({
        "order_no": _ORDER_NO,
        "subject": {"type": "string", "minLength": 1, "maxLength": 120},
        "detail": {"type": "string", "minLength": 1, "maxLength": 1000},
        "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 80},
    }, ["order_no", "subject", "detail", "idempotency_key"]), timeout_ms=15000),
    ToolSpec("apply_change", "1.0.0", "WRITE", WRITE_ROLES, _obj({
        "change_id": {"type": "string", "minLength": 3, "maxLength": 24},
        "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 80},
    }, ["change_id", "idempotency_key"]), timeout_ms=15000),
    ToolSpec("verify_change", "1.0.0", "WRITE", WRITE_ROLES, _obj({
        "change_id": {"type": "string", "minLength": 3, "maxLength": 24},
    }, ["change_id"]), timeout_ms=15000),
)

TOOL_SPECS_BY_NAME = {s.tool_name: s for s in CORE_TOOL_SPECS}


def get_spec(tool_name: str) -> ToolSpec | None:
    return TOOL_SPECS_BY_NAME.get(tool_name)
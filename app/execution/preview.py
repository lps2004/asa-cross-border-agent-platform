# -*- coding: utf-8 -*-
"""M21 read-only execution preflight preview (no writes, no ID allocation)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.decisions.gate_ledger import parse_json
from app.domain.errors import AppError, ErrorCode
from app.execution.contracts import WRITE_ACTIONS, effective_payload
from app.execution.presentation import action_label, write_action_labels
from app.execution.replan import build_replan_diff
from app.execution.validity import coerce_dt, coerce_now, derive_validity_fields
from app.infrastructure.db import business_connect
from app.rules.common import half_up_int
from services.supply.procurement import ProcurementFulfillmentService
from services.supply.service import SupplyService

_REPLAN_REASONS = {"REPLAN_REQUIRED", "SNAPSHOT_CHANGED", "APPROVAL_MISMATCH", "SUPERSEDED_BY_SNAPSHOT"}
_PREVIEW_ASSUMPTIONS = [
    "本接口仅做只读执行前预演，不生成真实采购单/头程单号，不写入业务表、审批/执行账本或审计记录。",
    "预计写入分组与执行器口径一致：采购单按供应商分组，头程单按（供应商，运输方式）分组；数量与金额按冻结明细与已批准范围计算。",
    "实际执行仍由服务端重新校验时效、快照、计划漂移、角色、幂等与任务状态，预演结果不构成执行承诺。",
]


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _iso(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _decide_json(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        parsed = parse_json(raw)
        return parsed if isinstance(parsed, dict) else None
    return None


def _add_blocker(blockers: list[dict[str, str]], code: str, message: str) -> None:
    if any(item["code"] == code and item["message"] == message for item in blockers):
        return
    blockers.append({"code": code, "message": message})


def _has_code(blockers: list[dict[str, str]], codes: set[str]) -> bool:
    return any(item["code"] in codes for item in blockers)


def _expiry_blocker(reason: str | None) -> tuple[str, str]:
    if reason == "PROPOSAL_EXPIRED":
        return "PLAN_EXPIRED", "补货需求时效已过期，需要重新计算补货需求后重新提交审批。"
    if reason == "REPLAN_REQUIRED" or reason in _REPLAN_REASONS:
        return "REPLAN_REQUIRED", "补货计划或快照已变化，需要按最新快照重新计算补货需求。"
    if reason in {"APPLY_EXPIRED", "APPROVAL_APPLY_EXPIRED"}:
        return "APPROVAL_APPLY_EXPIRED", "执行窗口已过期，请重新发起审批。"
    if reason == "GATE_EXPIRED":
        return "GATE_EXPIRED", "审批已超时过期。"
    return "CHANGE_NOT_APPLYABLE", "该变更已过期，不可执行。"


def _preview_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_lines = payload.get("lines") if isinstance(payload, dict) else None
    lines: list[dict[str, Any]] = []
    for raw in raw_lines or []:
        if not isinstance(raw, dict):
            continue
        sku_id = str(raw.get("sku_id") or "")
        if not sku_id:
            continue
        qty = _as_int(raw.get("qty"))
        unit_cost = _as_int(raw.get("unit_cost_cents"))
        if unit_cost <= 0 and qty > 0 and _as_int(raw.get("est_cost_cents")) > 0:
            unit_cost = _as_int(raw.get("est_cost_cents")) // qty
        lines.append({
            "sku_id": sku_id,
            "warehouse_id": str(raw.get("warehouse_id") or payload.get("warehouse_id") or ""),
            "supplier_id": str(raw.get("supplier_id") or ""),
            "qty": qty,
            "transport": raw.get("transport"),
            "unit_cost_cents": unit_cost,
            "est_cost_cents": _as_int(raw.get("est_cost_cents")) or qty * unit_cost,
            "arrival_date": raw.get("arrival_date"),
            "classification": raw.get("classification"),
        })
    return sorted(lines, key=lambda item: item["sku_id"])


def _resolve_scope(
    row: dict[str, Any],
    payload: dict[str, Any],
    all_lines: list[dict[str, Any]],
    blockers: list[dict[str, str]],
) -> dict[str, Any]:
    action = str(row.get("action") or "")
    status = str(row.get("status") or "")
    gate_status = str(row.get("gate_status") or "")
    approved_scope = status == "APPROVED" and gate_status == "APPROVED"
    requested_ids = sorted(line["sku_id"] for line in all_lines)
    requested_cost = sum(line["qty"] * line["unit_cost_cents"] for line in all_lines)

    if not approved_scope:
        return {
            "scope_basis": "REQUESTED_ALL",
            "approved_sku_ids": requested_ids if action == "replenishment" else None,
            "approved_amount_cents": requested_cost if action == "replenishment" else _as_int(row.get("amount_cents")),
            "selected_lines": all_lines,
        }

    if action != "replenishment":
        return {
            "scope_basis": "GATE_DECISION",
            "approved_sku_ids": None,
            "approved_amount_cents": _as_int(row.get("amount_cents")),
            "selected_lines": [],
        }

    decision = _decide_json(row.get("decision_json"))
    approved_raw = decision.get("approved_sku_ids") if isinstance(decision, dict) else None
    if not isinstance(approved_raw, list) or not approved_raw:
        _add_blocker(blockers, "APPROVAL_MISMATCH", "审批决策缺少 approved_sku_ids，无法确定批准范围。")
        return {
            "scope_basis": "GATE_DECISION",
            "approved_sku_ids": [],
            "approved_amount_cents": 0,
            "selected_lines": [],
        }
    approved_ids = sorted({str(sku) for sku in approved_raw if str(sku)})
    by_sku = {line["sku_id"]: line for line in all_lines}
    missing = [sku for sku in approved_ids if sku not in by_sku]
    if missing:
        _add_blocker(
            blockers,
            "APPROVAL_MISMATCH",
            f"已批准 SKU 不在冻结明细中：{', '.join(missing)}。",
        )
    selected = [by_sku[sku] for sku in approved_ids if sku in by_sku]
    return {
        "scope_basis": "GATE_DECISION",
        "approved_sku_ids": approved_ids,
        "approved_amount_cents": sum(line["qty"] * line["unit_cost_cents"] for line in selected),
        "selected_lines": selected,
    }


def _supplier_name(procurement: dict[str, Any] | None, supplier_id: str) -> str:
    if isinstance(procurement, dict):
        for card in procurement.get("suppliers") or []:
            if str(card.get("supplier_id")) == supplier_id and card.get("supplier_name"):
                return str(card["supplier_name"])
        for order in procurement.get("orders") or []:
            if str(order.get("supplier_id")) == supplier_id and order.get("supplier_name"):
                return str(order["supplier_name"])
    return supplier_id


def _expected_writes(
    payload: dict[str, Any],
    selected_lines: list[dict[str, Any]],
    procurement: dict[str, Any] | None,
    blockers: list[dict[str, str]],
) -> dict[str, Any]:
    action = "replenishment"
    warehouse_id = str(payload.get("warehouse_id") or "")
    usable = [line for line in selected_lines if line["qty"] > 0]
    po_groups: dict[str, list[dict[str, Any]]] = {}
    so_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for line in usable:
        supplier_id = line["supplier_id"] or "UNKNOWN"
        po_groups.setdefault(supplier_id, []).append(line)
        so_groups.setdefault((supplier_id, str(line["transport"] or "UNKNOWN")), []).append(line)

    purchase_orders: list[dict[str, Any]] = []
    for supplier_id in sorted(po_groups):
        group = po_groups[supplier_id]
        total = sum(item["qty"] * item["unit_cost_cents"] for item in group)
        arrival_max = max((_iso(item.get("arrival_date")) or "" for item in group), default="")
        purchase_orders.append({
            "draft_key": f"supplier:{supplier_id}",
            "supplier_id": supplier_id,
            "supplier_name": _supplier_name(procurement, supplier_id),
            "warehouse_id": warehouse_id,
            "currency": "USD",
            "total_qty": sum(item["qty"] for item in group),
            "total_amount_cents": total,
            "expected_arrival_date": arrival_max or None,
            "lines": [
                {
                    "line_no": idx,
                    "sku_id": item["sku_id"],
                    "qty": item["qty"],
                    "unit_cost_cents": item["unit_cost_cents"],
                    "line_amount_cents": item["qty"] * item["unit_cost_cents"],
                }
                for idx, item in enumerate(group, start=1)
            ],
        })

    shipping_orders: list[dict[str, Any]] = []
    for supplier_id, transport in sorted(so_groups):
        group = so_groups[(supplier_id, transport)]
        eta = max((_iso(item.get("arrival_date")) or "" for item in group), default="")
        shipping_orders.append({
            "draft_key": f"supplier:{supplier_id}:transport:{transport}",
            "supplier_id": supplier_id,
            "supplier_name": _supplier_name(procurement, supplier_id),
            "warehouse_id": warehouse_id,
            "transport_mode": transport,
            "eta_date": eta or None,
            "total_qty": sum(item["qty"] for item in group),
            "lines": [
                {"line_no": idx, "sku_id": item["sku_id"], "qty": item["qty"]}
                for idx, item in enumerate(group, start=1)
            ],
        })

    notes = [
        "仅预演：不生成真实单号，不写入 purchase_orders / shipping_orders / replenish_executions 或审计记录。",
        "采购单草稿按供应商分组；头程运输单草稿按（供应商，运输方式）分组。",
        "实际执行会重新校验冻结明细、SKU 当前成本/供应商/仓库与快照一致性。",
    ]
    if not usable:
        notes.append("当前预演范围内没有可生成单据的正数量明细。")
    return {
        "write_actions": list(WRITE_ACTIONS.get(action, [])),
        "write_action_labels": write_action_labels(action),
        "writes_performed": 0,
        "purchase_order_count": len(purchase_orders),
        "shipping_order_count": len(shipping_orders),
        "purchase_orders": purchase_orders,
        "shipping_orders": shipping_orders,
        "notes": notes,
    }


def _supplier_risks(
    procurement: dict[str, Any] | None,
    selected_lines: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(procurement, dict):
        return []
    cards = {str(card.get("supplier_id")): card for card in procurement.get("suppliers") or []}
    supplier_ids = sorted({line["supplier_id"] for line in selected_lines if line["supplier_id"]})
    risks: list[dict[str, Any]] = []
    for supplier_id in supplier_ids:
        card = cards.get(supplier_id)
        if not card:
            risks.append({
                "supplier_id": supplier_id,
                "supplier_name": _supplier_name(procurement, supplier_id),
                "scorecard_status": "NOT_FOUND",
                "score": None,
                "on_time_rate_bps": None,
                "sample_size": 0,
                "min_sample": None,
                "completed_po_count": 0,
                "open_po_count": 0,
                "overdue_po_count": 0,
                "qc_exception_po_count": 0,
                "qty_discrepancy_po_count": 0,
                "sample_insufficient": True,
                "risk_notes": ["当前采购履约读模型中没有该供应商的评分卡记录，不推断评分。"],
            })
            continue
        status = str(card.get("status") or "")
        notes: list[str] = []
        if status == "INSUFFICIENT_SAMPLE":
            notes.append(str(card.get("message") or "样本不足，暂不评分"))
        elif status == "INSUFFICIENT_TIMING":
            notes.append(str(card.get("message") or "缺少收货时间戳，暂不评分"))
        elif status == "SCORED":
            if card.get("on_time_rate_bps") is not None:
                notes.append(
                    f"近 {card.get('window_days')} 天准时率 {_as_int(card.get('on_time_rate_bps')) / 100:.2f}%"
                    f"（样本 {_as_int(card.get('sample_size'))} 张）"
                )
        else:
            notes.append(str(card.get("message") or "暂无供应商评分"))
        if _as_int(card.get("overdue_po_count")) > 0:
            notes.append(f"有 {_as_int(card.get('overdue_po_count'))} 张未到齐采购单已逾期")
        if _as_int(card.get("qc_exception_po_count")) > 0:
            notes.append(f"近窗口有 {_as_int(card.get('qc_exception_po_count'))} 张已完成采购单存在质检异常")
        if _as_int(card.get("qty_discrepancy_po_count")) > 0:
            notes.append(f"近窗口有 {_as_int(card.get('qty_discrepancy_po_count'))} 张已完成采购单存在数量差异")
        risks.append({
            "supplier_id": supplier_id,
            "supplier_name": str(card.get("supplier_name") or supplier_id),
            "scorecard_status": status or "UNKNOWN",
            "score": card.get("score"),
            "on_time_rate_bps": card.get("on_time_rate_bps"),
            "sample_size": _as_int(card.get("sample_size")),
            "min_sample": card.get("min_sample"),
            "completed_po_count": _as_int(card.get("completed_po_count")),
            "open_po_count": _as_int(card.get("open_po_count")),
            "overdue_po_count": _as_int(card.get("overdue_po_count")),
            "qc_exception_po_count": _as_int(card.get("qc_exception_po_count")),
            "qty_discrepancy_po_count": _as_int(card.get("qty_discrepancy_po_count")),
            "sample_insufficient": status == "INSUFFICIENT_SAMPLE",
            "risk_notes": notes,
        })
    return risks


def _basic_expected_writes(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    writes = list(WRITE_ACTIONS.get(action, []))
    return {
        "write_actions": writes,
        "write_action_labels": write_action_labels(action, writes),
        "writes_performed": 0,
        "purchase_order_count": 0,
        "shipping_order_count": 0,
        "purchase_orders": [],
        "shipping_orders": [],
        "notes": [
            "非补货动作只提供基础执行预演；不猜测领域明细，不生成单号，不写库。",
            "实际写入仍由执行器按负载、金额、状态与幂等规则校验。",
        ],
    }


def _citations(current_plan: dict[str, Any] | None, procurement: dict[str, Any] | None) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for source in (current_plan, procurement):
        if not isinstance(source, dict):
            continue
        for item in source.get("citations") or []:
            text = str(item)
            if text not in seen:
                seen.add(text)
                items.append(text)
    return items


def build_change_preview(
    row: dict[str, Any],
    *,
    current_plan: dict[str, Any] | None = None,
    procurement: dict[str, Any] | None = None,
    preflight_error: dict[str, str] | None = None,
    workbench_error: str | None = None,
    procurement_error: str | None = None,
    now: Any = None,
) -> dict[str, Any]:
    """Build a read-only execution preview from a loaded change row and read models."""
    action = str(row.get("action") or "")
    status = str(row.get("status") or "")
    gate_status = str(row.get("gate_status") or "")
    task_status = str(row.get("task_status") or "")
    run_status = str(row.get("run_status") or "")
    execution_state = str(row.get("execution_state") or "")
    blocked_reason = str(row.get("blocked_reason") or "")
    change_id = str(row.get("change_id") or "")
    payload = row.get("payload")
    if not isinstance(payload, dict):
        payload = parse_json(row.get("payload_json")) or {}
    if not isinstance(payload, dict):
        payload = {}

    now_dt = coerce_now(now)
    gate_dt = coerce_dt(row.get("expires_at") if row.get("expires_at") is not None else row.get("gate_expires_at"))
    apply_dt = coerce_dt(row.get("apply_expires_at"))
    demand_raw = row.get("demand_valid_until")
    if demand_raw is None and action == "replenishment":
        demand_raw = payload.get("demand_valid_until")
    demand_dt = coerce_dt(demand_raw) if action == "replenishment" else None
    blockers: list[dict[str, str]] = []

    derived = derive_validity_fields(
        action=action,
        change_status=status,
        gate_status=gate_status,
        expires_at=gate_dt,
        apply_expires_at=apply_dt,
        demand_valid_until=demand_dt,
        blocked_reason=blocked_reason,
        now=now_dt,
    )
    candidates = [d for d in (gate_dt, apply_dt if gate_status == "APPROVED" else None, demand_dt if action == "replenishment" else None) if d is not None]
    effective = min(candidates) if candidates else None
    validity_state = str(derived.get("validity_state") or "VALID")
    expired_reason = derived.get("expired_reason")
    if validity_state == "VALID" and effective is not None and effective <= now_dt:
        validity_state = "EXPIRED"
        expired_reason = "APPLY_EXPIRED" if gate_status == "APPROVED" else "GATE_EXPIRED"
    remaining_seconds = max(0, int((effective - now_dt).total_seconds())) if effective is not None else None
    replan_available = bool(action == "replenishment" and validity_state in {"EXPIRED", "REPLAN_REQUIRED"})

    all_lines = _preview_lines(payload)
    scope = _resolve_scope(row, payload, all_lines, blockers)

    # Status / lifecycle blockers (mirror apply_change ordering and messages).
    if execution_state == "SUCCEEDED" or status == "APPLIED":
        _add_blocker(blockers, "CHANGE_NOT_APPLYABLE", "该变更已执行成功，不可重复执行（可查看回执与核对记录）。")
    elif execution_state in {"EXECUTING", "UNKNOWN"} or status == "APPLYING":
        _add_blocker(blockers, "CHANGE_NOT_APPLYABLE", "该变更正在执行或执行结果待确认，请查看回执，不可重复触发。")
    elif execution_state == "FAILED" or status == "FAILED":
        _add_blocker(blockers, "CHANGE_NOT_APPLYABLE", "该变更上次执行失败，请查看回执与核对结论，不可直接重复触发。")
    elif status == "PENDING_GATE":
        _add_blocker(blockers, "GATE_NOT_APPROVED", "变更仍在等待人工审批，尚未具备执行条件。")
    elif status == "REJECTED":
        _add_blocker(blockers, "GATE_NOT_APPROVED", "审批已拒绝，该变更不可执行。")
    elif status == "EXPIRED":
        if blocked_reason in _REPLAN_REASONS or validity_state == "REPLAN_REQUIRED":
            code, msg = "REPLAN_REQUIRED", "补货计划或快照已变化，需要按最新快照重新计算补货需求。"
        elif blocked_reason == "PROPOSAL_EXPIRED" or expired_reason == "PROPOSAL_EXPIRED":
            code, msg = _expiry_blocker("PROPOSAL_EXPIRED")
        elif blocked_reason in {"APPLY_EXPIRED", "APPROVAL_APPLY_EXPIRED"} or expired_reason in {"APPLY_EXPIRED", "APPROVAL_APPLY_EXPIRED"} or gate_status == "APPROVED":
            code, msg = _expiry_blocker("APPROVAL_APPLY_EXPIRED")
        else:
            code, msg = _expiry_blocker(expired_reason or "GATE_EXPIRED")
        _add_blocker(blockers, code, msg)
    elif status != "APPROVED":
        _add_blocker(blockers, "CHANGE_NOT_APPLYABLE", f"当前状态 {status or 'UNKNOWN'} 不可执行。")

    if status == "APPROVED":
        if gate_status != "APPROVED":
            _add_blocker(blockers, "GATE_NOT_APPROVED", "审批尚未通过，不可执行。")
        if task_status and task_status != "READY":
            _add_blocker(blockers, "CHANGE_NOT_APPLYABLE", f"任务状态为 {task_status}，尚未就绪。")
        if run_status and run_status != "IN_PROGRESS":
            _add_blocker(blockers, "CHANGE_NOT_APPLYABLE", "运行已不在进行中，不可执行。")
        if validity_state != "VALID":
            code, msg = _expiry_blocker(expired_reason)
            _add_blocker(blockers, code, msg)

    if status in {"PENDING_GATE", "APPROVED"} and validity_state != "VALID":
        code, msg = _expiry_blocker(expired_reason)
        _add_blocker(blockers, code, msg)
    elif status == "PENDING_GATE" and gate_status == "EXPIRED":
        _add_blocker(blockers, "GATE_EXPIRED", "审批已超时过期。")

    plan_comparison = None
    citations: list[str] = []
    assumptions = list(_PREVIEW_ASSUMPTIONS)
    if action == "replenishment":
        if current_plan is not None:
            plan_comparison = build_replan_diff(row, current_plan, now=now_dt)
            old_policy = payload.get("policy_version")
            current_policy = current_plan.get("policy_version")
            policy_mismatch = bool(old_policy and current_policy and old_policy != current_policy)
            if policy_mismatch:
                # Legacy v1 frozen changes remain valid for execution (apply_change
                # only verifies snapshot + frozen line consistency). Comparing their
                # v1 quantities against v5 is informational and must not block them.
                plan_comparison = {
                    **plan_comparison,
                    "comparable": False,
                    "policy_mismatch": True,
                    "reference_only": True,
                    "reason": "POLICY_VERSION_MISMATCH",
                    "note": (
                        f"冻结申请使用旧策略 {old_policy}，当前补货工作台为 {current_policy}；"
                        "两套策略的数量不可直接比较，下方差异仅供参考。实际执行仍按冻结明细、"
                        "快照一致性与时效校验。"
                    ),
                }
                assumptions.append(
                    f"冻结申请策略为 {old_policy}，当前工作台策略为 {current_policy}；"
                    "本次不把跨策略差异视为执行阻断，仅做参考展示。"
                )
            else:
                plan_comparison = {**plan_comparison, "comparable": True, "policy_mismatch": False, "reference_only": False}
                citations = _citations(current_plan, procurement)
                if status == "APPROVED":
                    if plan_comparison.get("reason") == "SNAPSHOT_CHANGED":
                        _add_blocker(blockers, "SNAPSHOT_CHANGED", "库存快照已变化，需要重新计算补货需求。")
                    elif plan_comparison.get("changed") and not _has_code(blockers, {"REPLAN_REQUIRED", "SNAPSHOT_CHANGED"}):
                        _add_blocker(blockers, "REPLAN_REQUIRED", "补货计划相对冻结快照已变化，需要重新计算补货需求。")
            if not citations:
                citations = _citations(current_plan, procurement)
        else:
            if status == "APPROVED":
                _add_blocker(blockers, "DATA_INCOMPLETE", "无法读取当前补货计划口径，未能完成漂移校验。")
        if preflight_error:
            code = str(preflight_error.get("code") or "REPLAN_REQUIRED")
            message = str(preflight_error.get("message") or "服务端执行前校验未通过。")
            if not any(item["code"] == code for item in blockers):
                _add_blocker(blockers, code, message)
        if workbench_error:
            assumptions.append(f"当前补货工作台读取失败：{workbench_error}")
        if procurement_error:
            assumptions.append(f"采购履约读模型暂不可用：{procurement_error}；本次未叠加供应商风险。")
        if summary := (current_plan or {}).get("summary"):
            assumptions.append(
                f"当前 v5 工作台基准：建议 {_as_int(summary.get('suggestion_count'))} 个 SKU，"
                f"计划成本 {_as_int(summary.get('total_cost_cents')) / 100:.2f} 美元，"
                f"预算 {_as_int(summary.get('budget_cents')) / 100:.2f} 美元。"
            )
    else:
        if procurement_error:
            assumptions.append(f"采购履约读模型暂不可用：{procurement_error}。")

    if action == "replenishment":
        expected_writes = _expected_writes(payload, scope["selected_lines"], procurement, blockers)
        supplier_risks = _supplier_risks(procurement, scope["selected_lines"])
        budget_cents = payload.get("budget_cents")
        if budget_cents is None and isinstance(current_plan, dict):
            budget_cents = (current_plan.get("summary") or {}).get("budget_cents")
        budget_cents = _as_int(budget_cents) if budget_cents is not None else None
        total_cost_cents = sum(line["qty"] * line["unit_cost_cents"] for line in scope["selected_lines"])
        if budget_cents is None or budget_cents <= 0:
            budget = {
                "total_cost_cents": total_cost_cents,
                "budget_cents": budget_cents,
                "budget_ok": None,
                "utilization_bps": None,
            }
        else:
            budget = {
                "total_cost_cents": total_cost_cents,
                "budget_cents": budget_cents,
                "budget_ok": total_cost_cents <= budget_cents,
                "utilization_bps": half_up_int(total_cost_cents * 10000, budget_cents),
            }
        if scope["scope_basis"] == "REQUESTED_ALL":
            assumptions.append("申请尚未批准，预计写入按全部申请明细预演；最终以审批人批准范围为准确认。")
        else:
            assumptions.append("申请已批准，预计写入严格按审批决策记录的 approved_sku_ids 范围预演。")
        preview_level = "FULL"
    else:
        expected_writes = _basic_expected_writes(action, payload)
        supplier_risks = []
        total_amount = _as_int(row.get("amount_cents"))
        budget = {
            "total_cost_cents": total_amount,
            "budget_cents": None,
            "budget_ok": None,
            "utilization_bps": None,
        }
        preview_level = "BASIC"
        assumptions.append("非补货动作不提供冻结明细分组、计划漂移或供应商风险叠加，仅做执行前基础状态与时效预演。")

    execution_ready = bool(
        status == "APPROVED"
        and gate_status == "APPROVED"
        and not blockers
    )

    return {
        "change_id": change_id,
        "action": action,
        "action_label": action_label(action),
        "gate_id": row.get("gate_id"),
        "change_status": status,
        "gate_status": gate_status or None,
        "task_status": task_status or None,
        "execution_state": execution_state or None,
        "warehouse_id": str(payload.get("warehouse_id") or "") if action == "replenishment" else None,
        "amount_cents": _as_int(row.get("amount_cents")) if row.get("amount_cents") is not None else None,
        "preview_level": preview_level,
        "execution_ready": execution_ready,
        "blocking_reasons": blockers,
        "scope_basis": scope["scope_basis"],
        "approved_sku_ids": scope["approved_sku_ids"],
        "approved_amount_cents": scope["approved_amount_cents"],
        "validity": {
            "validity_state": validity_state,
            "expired_reason": expired_reason,
            "replan_available": replan_available,
            "expires_at": _iso(gate_dt),
            "apply_expires_at": _iso(apply_dt),
            "demand_valid_until": _iso(demand_dt),
            "effective_deadline": _iso(effective),
            "remaining_seconds": remaining_seconds,
            "ttl_note": "需求时效按 v5 规则（常规 240 分钟 / 紧急 60 分钟）；审批通过后生成 15 分钟执行窗口。" if action == "replenishment" else "审批截止时间由 gate 控制；批准后按执行窗口校验。",
        },
        "plan_comparison": plan_comparison,
        "expected_writes": expected_writes,
        "budget": budget,
        "supplier_risks": supplier_risks,
        "citations": citations,
        "assumptions": assumptions,
        "writes_performed": 0,
        "generated_at": now_dt.isoformat(timespec="seconds"),
    }


class ExecutionPreviewService:
    """Load a change (tenant/role-scoped) and assemble the read-only preview."""

    def __init__(self, *, control_database: str | None, supply_database: str | None):
        self.control_database = control_database
        self.supply_database = supply_database

    @staticmethod
    def _owner_tenant(ctx, user_id: str) -> str | None:
        conn = business_connect("intel", ctx.runtime.database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT tenant_id FROM users WHERE user_id=%s", (user_id,))
                row = cur.fetchone()
                return row["tenant_id"] if row else None
        finally:
            conn.close()

    def load_change(self, ctx, change_id: str) -> dict[str, Any]:
        conn = business_connect("control", self.control_database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT c.*, s.user_id AS session_user_id, g.gate_id, g.status AS gate_status, "
                    " g.decision_json, g.expires_at AS gate_expires_at, t.status AS task_status, "
                    " t.blocked_reason, e.state AS execution_state, r.status AS run_status "
                    "FROM changes c LEFT JOIN sessions s ON s.session_id=c.session_id "
                    "LEFT JOIN gates g ON g.change_id=c.change_id "
                    "LEFT JOIN tasks t ON t.change_id=c.change_id "
                    "LEFT JOIN executions e ON e.change_id=c.change_id "
                    "LEFT JOIN runs r ON r.run_id=c.run_id WHERE c.change_id=%s",
                    (change_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
        owner = row["user_id"]
        if row.get("session_user_id") not in (None, owner):
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
        if self._owner_tenant(ctx, owner) != ctx.principal.tenant_id:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
        if row["user_id"] != ctx.principal.user_id and not any(
            ctx.principal.has_role(role) for role in ("MANAGER", "EXECUTOR", "AUDITOR", "ADMIN")
        ):
            raise AppError(ErrorCode.FORBIDDEN, "change is outside authorized scope")
        row = dict(row)
        row["payload"] = parse_json(row.get("payload_json")) or {}
        return row

    def preview(self, ctx, change_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        row = self.load_change(ctx, change_id)
        action = str(row.get("action") or "")
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        current_plan: dict[str, Any] | None = None
        procurement: dict[str, Any] | None = None
        preflight_error: dict[str, str] | None = None
        workbench_error: str | None = None
        procurement_error: str | None = None

        if action == "replenishment":
            warehouse_id = str(payload.get("warehouse_id") or "")
            supply = SupplyService(database=self.supply_database)
            if warehouse_id:
                try:
                    current_plan = supply.replenishment_workbench(warehouse_id)
                except AppError as exc:
                    workbench_error = exc.message
                try:
                    procurement = ProcurementFulfillmentService(database=self.supply_database).overview(warehouse_id)
                except AppError as exc:
                    procurement_error = exc.message
            else:
                workbench_error = "补货申请缺少仓库编号"
                procurement_error = "补货申请缺少仓库编号"

            if str(row.get("status") or "") == "APPROVED" and str(row.get("gate_status") or "") == "APPROVED":
                try:
                    effective = effective_payload(row, {"decision_json": row.get("decision_json")})
                    if effective.get("lines"):
                        supply.check_replenishment_current(
                            effective, now=coerce_now(now),
                        )
                except AppError as exc:
                    preflight_error = {"code": exc.code.value, "message": exc.message}

        result = build_change_preview(
            row,
            current_plan=current_plan,
            procurement=procurement,
            preflight_error=preflight_error,
            workbench_error=workbench_error,
            procurement_error=procurement_error,
            now=now,
        )
        # Guarantee the write-safety assertion is explicit even if builder evolution changes.
        result["writes_performed"] = 0
        return result

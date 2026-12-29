# -*- coding: utf-8 -*-
"""M6 A04/A05/A06 domain analysis handlers built on the pure M6 rules."""
from __future__ import annotations

from typing import Any

from app.rules.contribution import compute_line_contribution, recalc_contribution_after_refund
from app.rules.fulfillment import evaluate_fulfillment_risk
from app.rules.voc import compute_voc_complaint_rate


def default_domain_data(warehouse_id: str, as_of: str) -> dict[str, Any]:
    """Canonical deterministic M6 demo dataset (no external platform / no credentials)."""
    orders = [
        {"order_id": "SO-M6-0001", "status": "PAID", "promise_at": "2026-12-27T21:00:00+08:00",
         "warehouse_id": warehouse_id, "carrier": "UPS"},
        {"order_id": "SO-M6-0002", "status": "PAID", "promise_at": "2026-12-28T09:00:00+08:00",
         "warehouse_id": warehouse_id, "carrier": "UPS"},
        {"order_id": "SO-M6-0003", "status": "CANCELLED", "promise_at": "2026-12-26T09:00:00+08:00",
         "warehouse_id": warehouse_id, "carrier": "UPS"},
    ]
    outbound = {
        "SO-M6-0001": {"status": "PENDING"},
        "SO-M6-0002": {"status": "SHIPPED", "shipped_at": "2026-12-28T08:00:00+08:00"},
    }
    signed = [{"order_id": f"SO-VOC-{i:04d}", "signed_at": "2026-12-20T10:00:00+08:00"}
              for i in range(1, 101)]
    complaints = [{"order_id": f"SO-VOC-{i:04d}", "ticket_id": f"VOC-T-{i:03d}"} for i in range(1, 13)]
    internal = [{"order_id": "SO-VOC-0100", "source": "INTERNAL_TICKET"}]
    contribution_line = {
        "sku_id": "SKU-1001", "revenue": "43.80", "platform_fee": "6.57",
        "ad_spend": "8.00", "logistics_cost": "10.00",
    }
    return {
        "as_of": as_of,
        "orders": orders,
        "outbound_by_order": outbound,
        "signed_orders": signed,
        "complaints": complaints,
        "internal_tickets": internal,
        "packages_complete": True,
        "contribution_lines": [contribution_line],
        "refund_context": {"refund_amount": "19.90", "return_status": "RETURNED", "finance_cost_reversal": "5.00"},
    }


def analyze_fulfillment(
    warehouse_id: str, as_of: str, *, data: dict[str, Any] | None = None, snapshot_id: str = "SNP",
) -> dict[str, Any]:
    d = data if data is not None else default_domain_data(warehouse_id, as_of)
    res = evaluate_fulfillment_risk(d["orders"], as_of, outbound_by_order=d.get("outbound_by_order"))
    citations = [f"snapshot:{snapshot_id}:fulfillment", "metric:fulfillment_risk_v1"]
    risks = res["risks"]
    facts = [f"履约风险订单 {res['risk_count']} 单（评估 {res['evaluated']} 单，排除已取消 {len(res['excluded_cancelled'])} 单）。"]
    facts.extend(
        f"{r['order_id']} 承诺 {r['promise_at']} 已超时 {r['overdue_hours']}h 且未出库（{r['reason_code']}）。"
        for r in risks[:5]
    )
    return {
        "domain": "fulfillment",
        "action": "fulfillment",
        "status": "OK",
        "rule_result": res,
        "metrics": [{
            "metric_key": "fulfillment_risk_orders", "value": str(res["risk_count"]),
            "unit": "orders", "citation": citations[0],
        }, {
            "metric_key": "fulfillment_evaluated_orders", "value": str(res["evaluated"]),
            "unit": "orders", "citation": citations[0],
        }],
        "facts": facts,
        "hypotheses": ["若在承诺时间内完成出库，风险将自动解除。"],
        "limitations": ["仅基于当前快照可用的订单/WMS 出库状态；未触发任何改址或催单写动作。"],
        "citations": citations,
        "findings": [],
    }


def analyze_voc(
    warehouse_id: str, as_of: str, *, data: dict[str, Any] | None = None, snapshot_id: str = "SNP",
) -> dict[str, Any]:
    d = data if data is not None else default_domain_data(warehouse_id, as_of)
    res = compute_voc_complaint_rate(
        d["signed_orders"], d["complaints"], internal_tickets=d.get("internal_tickets"),
        packages_complete=bool(d.get("packages_complete", True)),
    )
    citations = [f"snapshot:{snapshot_id}:voc", "metric:voc_complaint_rate_v1"]
    if res["status"] == "OK":
        facts = [
            f"VOC 投诉率 {res['rate_percent']}%（{res['complaint_orders']}/{res['signed_orders']} 签收订单，按订单去重）。",
            f"内部工单 {res['internal_tickets_ignored']} 条未计入投诉分子。",
        ]
        metrics = [
            {"metric_key": "voc_complaint_rate", "value": str(res["rate_percent"]), "unit": "%", "citation": citations[1]},
            {"metric_key": "voc_signed_orders", "value": str(res["signed_orders"]), "unit": "orders", "citation": citations[0]},
            {"metric_key": "voc_complaint_orders", "value": str(res["complaint_orders"]), "unit": "orders", "citation": citations[0]},
        ]
        status = "OK"
    else:
        facts = [f"VOC 指标阻断：{res.get('reason')}（{res.get('error_code')}），不输出不可信比率。"]
        metrics = []
        status = "BLOCKED"
    return {
        "domain": "voc",
        "action": "voc",
        "status": status,
        "rule_result": res,
        "metrics": metrics,
        "facts": facts,
        "hypotheses": ["投诉率变化需结合促销与物流时效窗口观察，不代表因果。"],
        "limitations": ["分母仅含窗口内已签收订单；多包不完整时指标阻断。"],
        "citations": citations,
        "findings": [],
    }


def analyze_contribution(
    warehouse_id: str, as_of: str, *, data: dict[str, Any] | None = None, snapshot_id: str = "SNP",
) -> dict[str, Any]:
    d = data if data is not None else default_domain_data(warehouse_id, as_of)
    lines = d["contribution_lines"]
    line_values = []
    for line in lines:
        line_values.append(compute_line_contribution(line))
    total = sum(line_values)
    citations = [f"snapshot:{snapshot_id}:contribution", "metric:contribution_margin_v1"]
    refund = recalc_contribution_after_refund(
        total, d["refund_context"]["refund_amount"],
        return_status=d["refund_context"].get("return_status"),
        finance_cost_reversal=d["refund_context"].get("finance_cost_reversal"),
        finance_confirmed=True,
    )
    facts = [
        f"经营贡献（Decimal）合计 {total} USD（SKU-1001 43.80-6.57-8.00-10.00=19.23）。",
        f"退款 19.90 USD 后贡献 {refund['contribution']} USD；财务确认成本转回 5.00 后为 {refund['contribution']}。",
    ]
    return {
        "domain": "contribution",
        "action": "contribution",
        "status": "OK",
        "rule_result": {
            "line_contributions": [str(v) for v in line_values],
            "total_contribution": str(total),
            "refund_recalc": {k: str(v) if not isinstance(v, (bool, str, type(None))) else v for k, v in refund.items()},
        },
        "metrics": [
            {"metric_key": "contribution_margin", "value": str(total), "unit": "USD", "citation": citations[1]},
            {"metric_key": "contribution_after_refund", "value": str(refund["contribution"]), "unit": "USD", "citation": citations[0]},
        ],
        "facts": facts,
        "hypotheses": ["费用口径完整时贡献才可用于补货/定价决策。"],
        "limitations": ["缺任一费用行时 SKU 报告阻断；退货状态不自动冲回成本。"],
        "citations": citations,
        "findings": [],
    }


DOMAIN_ANALYZERS = {
    "fulfillment": analyze_fulfillment,
    "voc": analyze_voc,
    "contribution": analyze_contribution,
}
# -*- coding: utf-8 -*-
"""After-sales domain rules (RP-2026-12-v1) — pure deterministic code."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Collection, Iterable, Mapping

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, sha256_hex
from app.rules.common import half_up_int, to_local_naive_datetime


@dataclass(frozen=True)
class RefundPolicy:
    version: str = "RP-2026-12-v1"
    return_window_days: int = 15
    no_reason_window_days: int = 7
    final_sale_window_days: int = 7
    r1_threshold_cents: int = 10000
    approval_ttl_minutes: int = 1440
    apply_window_minutes: int = 15
    max_address_changes_per_order: int = 1
    reasons: tuple[str, ...] = ("no_reason", "quality", "damaged", "wrong_item")
    final_sale_categories: tuple[str, ...] = ("final_sale", "cross_border")
    merchant_fault_reasons: tuple[str, ...] = ("quality", "damaged", "wrong_item")

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "RefundPolicy":
        return cls(
            version=str(payload.get("version", cls.version)),
            return_window_days=int(payload.get("return_window_days", 15)),
            no_reason_window_days=int(payload.get("no_reason_window_days", 7)),
            final_sale_window_days=int(payload.get("final_sale_window_days", 7)),
            r1_threshold_cents=int(payload.get("r1_threshold_cents", 10000)),
            approval_ttl_minutes=int(payload.get("approval_ttl_minutes", 1440)),
            apply_window_minutes=int(payload.get("apply_window_minutes", 15)),
            max_address_changes_per_order=int(payload.get("max_address_changes_per_order", 1)),
            reasons=tuple(payload.get("reasons", cls.reasons)),
            final_sale_categories=tuple(payload.get("final_sale_categories", cls.final_sale_categories)),
            merchant_fault_reasons=tuple(payload.get("merchant_fault_reasons", cls.merchant_fault_reasons)),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "return_window_days": self.return_window_days,
            "no_reason_window_days": self.no_reason_window_days,
            "final_sale_window_days": self.final_sale_window_days,
            "r1_threshold_cents": self.r1_threshold_cents,
            "approval_ttl_minutes": self.approval_ttl_minutes,
            "apply_window_minutes": self.apply_window_minutes,
            "max_address_changes_per_order": self.max_address_changes_per_order,
            "reasons": list(self.reasons),
            "final_sale_categories": list(self.final_sale_categories),
            "merchant_fault_reasons": list(self.merchant_fault_reasons),
        }


@dataclass(frozen=True)
class OrderItem:
    item_id: int
    line_no: int
    qty: int
    unit_price_cents: int
    discount_share_cents: int
    returned_qty: int = 0
    opened: bool = False
    final_sale: bool = False
    cross_border: bool = False
    category: str = "standard"
    delivered_at: datetime | None = None


@dataclass(frozen=True)
class Order:
    order_no: str
    customer_id: str
    status: str
    goods_amount_cents: int
    freight_cents: int
    discount_cents: int
    paid_amount_cents: int
    items: tuple[OrderItem, ...]
    shipped_at: datetime | None = None
    delivered_at: datetime | None = None
    address_changed_count: int = 0


@dataclass(frozen=True)
class RefundItemRequest:
    item_id: int
    qty: int


@dataclass(frozen=True)
class RefundEligibility:
    eligible: bool
    error_code: ErrorCode | None
    message: str
    risk_tier: str | None = None
    requires_gate: str | None = None
    whole_order: bool | None = None
    checks: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "error_code": self.error_code.value if self.error_code else None,
            "message": self.message,
            "risk_tier": self.risk_tier,
            "requires_gate": self.requires_gate,
            "whole_order": self.whole_order,
            "checks": list(self.checks),
        }


@dataclass(frozen=True)
class RefundLine:
    item_id: int
    qty: int
    unit_price_cents: int
    discount_alloc_cents: int
    goods_refund_cents: int

    def to_dict(self) -> dict[str, int]:
        return {
            "item_id": self.item_id,
            "qty": self.qty,
            "unit_price_cents": self.unit_price_cents,
            "discount_alloc_cents": self.discount_alloc_cents,
            "goods_refund_cents": self.goods_refund_cents,
        }


@dataclass(frozen=True)
class RefundCalculation:
    calc_id: str
    policy_version: str
    order_no: str
    reason_code: str
    lines: tuple[RefundLine, ...]
    goods_refund_cents: int
    freight_refund_cents: int
    requested_total_cents: int
    remaining_before_cents: int
    whole_order: bool
    risk_tier: str
    requires_gate: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "calc_id": self.calc_id,
            "policy_version": self.policy_version,
            "order_no": self.order_no,
            "reason_code": self.reason_code,
            "lines": [line.to_dict() for line in self.lines],
            "goods_refund_cents": self.goods_refund_cents,
            "freight_refund_cents": self.freight_refund_cents,
            "requested_total_cents": self.requested_total_cents,
            "remaining_before_cents": self.remaining_before_cents,
            "whole_order": self.whole_order,
            "risk_tier": self.risk_tier,
            "requires_gate": self.requires_gate,
        }


@dataclass(frozen=True)
class Address:
    recipient: str
    phone: str
    province: str
    city: str
    district: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {
            "recipient": self.recipient,
            "phone": self.phone,
            "province": self.province,
            "city": self.city,
            "district": self.district,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class AddressChangeDecision:
    allowed: bool
    error_code: ErrorCode | None
    message: str
    risk_tier: str = "R1"
    requires_gate: str = "user_confirm"
    new_address: Address | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "error_code": self.error_code.value if self.error_code else None,
            "message": self.message,
            "risk_tier": self.risk_tier,
            "requires_gate": self.requires_gate,
            "new_address": self.new_address.as_dict() if self.new_address else None,
        }


def _fail(code: ErrorCode, message: str) -> RefundEligibility:
    return RefundEligibility(eligible=False, error_code=code, message=message)


def assess_refund_risk(reason_code: str, amount_cents: int, policy: RefundPolicy) -> tuple[str, str]:
    """R2 for no_reason or high amount; otherwise R1 buyer confirmation."""
    if reason_code == "no_reason" or int(amount_cents) > policy.r1_threshold_cents:
        return "R2", "approver_decision"
    return "R1", "user_confirm"


def _refund_amounts(
    order: Order,
    requests: Mapping[int, int],
    reason_code: str,
    whole_order: bool,
    policy: RefundPolicy,
) -> tuple[tuple[RefundLine, ...], int, int, int]:
    item_map = {item.item_id: item for item in order.items}
    lines: list[RefundLine] = []
    for item_id in sorted(requests):
        qty = int(requests[item_id])
        item = item_map[item_id]
        discount_alloc = half_up_int(item.discount_share_cents * qty, item.qty)
        goods_refund = item.unit_price_cents * qty - discount_alloc
        lines.append(RefundLine(
            item_id=item.item_id,
            qty=qty,
            unit_price_cents=item.unit_price_cents,
            discount_alloc_cents=discount_alloc,
            goods_refund_cents=goods_refund,
        ))
    goods_total = sum(line.goods_refund_cents for line in lines)
    freight_refund = 0
    if whole_order and reason_code in policy.merchant_fault_reasons:
        freight_refund = int(order.freight_cents)
    return tuple(lines), goods_total, freight_refund, goods_total + freight_refund


def evaluate_refund_eligibility(
    order: Order | None,
    *,
    user_id: str,
    reason_code: str,
    items: Iterable[RefundItemRequest],
    as_of: datetime | str,
    policy: RefundPolicy,
) -> RefundEligibility:
    if order is None or order.customer_id != user_id:
        return _fail(ErrorCode.OBJECT_NOT_FOUND, "order not found in caller scope")
    if reason_code not in policy.reasons:
        return _fail(ErrorCode.INVALID_ARGUMENT, f"unsupported reason_code: {reason_code}")
    if order.status == "CANCELLED":
        return _fail(ErrorCode.ORDER_CANCELLED, "cancelled order cannot be refunded")
    if order.status not in {"PAID", "SHIPPED", "DELIVERED"}:
        return _fail(ErrorCode.INVALID_ARGUMENT, f"unsupported order status: {order.status}")

    req_map: dict[int, int] = {}
    for req in items:
        if req.item_id in req_map:
            return _fail(ErrorCode.INVALID_QUANTITY, "duplicate item_id in refund request")
        req_map[req.item_id] = int(req.qty)
    if not req_map:
        return _fail(ErrorCode.INVALID_QUANTITY, "refund items must not be empty")

    item_map = {item.item_id: item for item in order.items}
    for item_id, qty in req_map.items():
        item = item_map.get(item_id)
        if item is None:
            return _fail(ErrorCode.OBJECT_NOT_FOUND, f"item {item_id} not found in order")
        if item.returned_qty >= item.qty:
            return _fail(ErrorCode.ALREADY_REFUNDED, f"item {item_id} already refunded")
        if qty <= 0 or qty > item.qty - item.returned_qty:
            return _fail(ErrorCode.INVALID_QUANTITY, f"invalid refund qty for item {item_id}")

    whole_order = len(req_map) == len(order.items) and all(
        req_map.get(item.item_id) == item.qty - item.returned_qty for item in order.items
    )
    if order.status == "PAID" and not whole_order:
        return _fail(ErrorCode.PARTIAL_REFUND_NOT_ALLOWED, "unshipped PAID order only allows whole-order refund")

    requested_items = [item_map[i] for i in sorted(req_map)]
    if reason_code == "no_reason":
        if any(item.final_sale or item.cross_border or item.category in policy.final_sale_categories
               for item in requested_items):
            return _fail(ErrorCode.INELIGIBLE_CATEGORY, "no_reason refund not allowed for final_sale/cross_border")
        if any(item.opened for item in requested_items):
            return _fail(ErrorCode.OPENED_NO_REASON, "opened item cannot use no_reason refund")

    if order.status in {"SHIPPED", "DELIVERED"}:
        if order.status == "DELIVERED":
            start = order.delivered_at or next(
                (item.delivered_at for item in requested_items if item.delivered_at is not None), None
            )
            if start is None:
                start = order.shipped_at
        else:
            start = order.shipped_at or order.delivered_at
        if start is None:
            return _fail(ErrorCode.DATA_INCOMPLETE, "missing shipping/delivery timestamp for refund window")
        start_dt = to_local_naive_datetime(start)
        as_of_dt = to_local_naive_datetime(as_of)
        if reason_code == "no_reason":
            window_days = policy.no_reason_window_days
        elif any(item.final_sale or item.category in policy.final_sale_categories for item in requested_items):
            window_days = policy.final_sale_window_days
        else:
            window_days = policy.return_window_days
        if as_of_dt - start_dt > timedelta(days=window_days):
            return _fail(ErrorCode.OUT_OF_WINDOW, f"refund window of {window_days} days has passed")

    lines, goods, freight, total = _refund_amounts(order, req_map, reason_code, whole_order, policy)
    risk_tier, requires_gate = assess_refund_risk(reason_code, total, policy)
    checks = ["scope", "status", "quantity", "policy", "window"]
    if order.status == "PAID":
        checks = ["scope", "status", "quantity", "policy", "whole_order"]
    return RefundEligibility(
        eligible=True,
        error_code=None,
        message="eligible",
        risk_tier=risk_tier,
        requires_gate=requires_gate,
        whole_order=whole_order,
        checks=tuple(checks),
    )


def calculate_refund(
    order: Order | None,
    *,
    user_id: str,
    reason_code: str,
    items: Iterable[RefundItemRequest],
    as_of: datetime | str,
    policy: RefundPolicy,
    refunded_cents: int = 0,
) -> RefundCalculation:
    req_list = list(items)
    decision = evaluate_refund_eligibility(
        order, user_id=user_id, reason_code=reason_code, items=req_list,
        as_of=as_of, policy=policy,
    )
    if not decision.eligible:
        raise AppError(decision.error_code or ErrorCode.INVALID_ARGUMENT, decision.message)
    assert order is not None
    req_map = {req.item_id: int(req.qty) for req in req_list}
    whole_order = bool(decision.whole_order)
    lines, goods, freight, total = _refund_amounts(order, req_map, reason_code, whole_order, policy)
    remaining_before = int(order.paid_amount_cents) - int(refunded_cents)
    if total > remaining_before:
        raise AppError(ErrorCode.AMOUNT_EXCEEDS_PAID, "requested refund exceeds paid amount")
    if total <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "refund total must be positive")
    risk_tier = decision.risk_tier or "R2"
    requires_gate = decision.requires_gate or "approver_decision"
    calc_payload = {
        "policy_version": policy.version,
        "order_no": order.order_no,
        "reason_code": reason_code,
        "lines": [line.to_dict() for line in lines],
        "freight_refund_cents": freight,
        "requested_total_cents": total,
    }
    calc_id = "CALC-" + sha256_hex(canonical_json(calc_payload))[:19]
    return RefundCalculation(
        calc_id=calc_id,
        policy_version=policy.version,
        order_no=order.order_no,
        reason_code=reason_code,
        lines=lines,
        goods_refund_cents=goods,
        freight_refund_cents=freight,
        requested_total_cents=total,
        remaining_before_cents=remaining_before,
        whole_order=whole_order,
        risk_tier=risk_tier,
        requires_gate=requires_gate,
    )


def parse_address_text(text: str, base: Address) -> Address:
    """Parse `province-city-detail` text; inherit recipient/phone/district from base."""
    raw = (text or "").strip()
    parts = raw.split("-", 2)
    if len(parts) != 3 or any(not p.strip() for p in parts):
        raise AppError(ErrorCode.INVALID_ADDRESS, "address must be province-city-detail")
    province, city, detail = (p.strip() for p in parts)
    return Address(
        recipient=base.recipient,
        phone=base.phone,
        province=province,
        city=city,
        district=base.district,
        detail=detail,
    )


def _address_fields_valid(addr: Address) -> bool:
    values = [addr.recipient, addr.phone, addr.province, addr.city, addr.district, addr.detail]
    if any(not isinstance(v, str) or not v.strip() for v in values):
        return False
    digits = [c for c in addr.phone if c.isdigit()]
    if len(digits) < 6 or len(addr.phone.strip()) > 20:
        return False
    return True


def evaluate_address_change(
    order: Order | None,
    *,
    user_id: str,
    current_address: Address | None,
    new_address: Address | None,
    serviceable_regions: Collection[tuple[str, str, str]] | set[tuple[str, str, str]],
    policy: RefundPolicy,
) -> AddressChangeDecision:
    if order is None or order.customer_id != user_id:
        return AddressChangeDecision(False, ErrorCode.OBJECT_NOT_FOUND, "order not found in caller scope")
    if order.status == "CANCELLED":
        return AddressChangeDecision(False, ErrorCode.ORDER_CANCELLED, "cancelled order cannot change address")
    if order.status != "PAID":
        return AddressChangeDecision(False, ErrorCode.SHIPPED_CANNOT_CHANGE, "shipped order cannot change address")
    if order.address_changed_count >= policy.max_address_changes_per_order:
        return AddressChangeDecision(False, ErrorCode.SECOND_CHANGE_FORBIDDEN, "address change limit reached")
    if current_address is None or new_address is None or not _address_fields_valid(new_address):
        return AddressChangeDecision(False, ErrorCode.INVALID_ADDRESS, "address fields are incomplete")
    if (new_address.province, new_address.city, new_address.district) not in set(serviceable_regions):
        return AddressChangeDecision(False, ErrorCode.OUT_OF_SERVICE_AREA, "new address is outside service area")
    if new_address == current_address:
        return AddressChangeDecision(False, ErrorCode.SAME_ADDRESS, "new address equals current address")
    return AddressChangeDecision(
        allowed=True,
        error_code=None,
        message="eligible",
        risk_tier="R1",
        requires_gate="user_confirm",
        new_address=new_address,
    )
# -*- coding: utf-8 -*-
"""M2 after-sales rules: eligibility, amounts, risk tier, address change."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.domain.errors import AppError, ErrorCode
from app.rules.aftersales import (
    Address,
    Order,
    OrderItem,
    RefundItemRequest,
    RefundPolicy,
    assess_refund_risk,
    calculate_refund,
    evaluate_address_change,
    evaluate_refund_eligibility,
    parse_address_text,
)

AS_OF = datetime(2026, 12, 28, 12, 0, 0)
POLICY = RefundPolicy()


def _item(item_id=1, line_no=1, qty=2, price=5000, discount=0, *, returned=0, opened=False,
          final_sale=False, cross_border=False, category=None, delivered_at=None):
    cat = category or ("final_sale" if final_sale else "cross_border" if cross_border else "standard")
    return OrderItem(
        item_id=item_id, line_no=line_no, qty=qty, unit_price_cents=price,
        discount_share_cents=discount, returned_qty=returned, opened=opened,
        final_sale=final_sale, cross_border=cross_border, category=cat, delivered_at=delivered_at,
    )


def _order(status="DELIVERED", items=None, *, customer="U-1", paid=None, freight=0, discount=0,
           delivered_at=None, shipped_at=None, changed=0, order_no="SO-1"):
    items = tuple(items or (_item(),))
    goods = sum(i.unit_price_cents * i.qty for i in items)
    discount = discount or sum(i.discount_share_cents for i in items)
    paid = paid if paid is not None else goods - discount + freight
    return Order(
        order_no=order_no, customer_id=customer, status=status,
        goods_amount_cents=goods, freight_cents=freight, discount_cents=discount,
        paid_amount_cents=paid, items=items,
        shipped_at=shipped_at, delivered_at=delivered_at,
        address_changed_count=changed,
    )


def _req(item_id=1, qty=1):
    return [RefundItemRequest(item_id=item_id, qty=qty)]


def test_other_buyers_order_is_object_not_found():
    order = _order(delivered_at=AS_OF - timedelta(days=1))
    res = evaluate_refund_eligibility(
        order, user_id="U-OTHER", reason_code="quality", items=_req(), as_of=AS_OF, policy=POLICY,
    )
    assert res.eligible is False and res.error_code == ErrorCode.OBJECT_NOT_FOUND
    missing = evaluate_refund_eligibility(
        None, user_id="U-1", reason_code="quality", items=_req(), as_of=AS_OF, policy=POLICY,
    )
    assert missing.error_code == ErrorCode.OBJECT_NOT_FOUND


def test_cancelled_and_invalid_quantity_and_already_refunded():
    cancelled = _order(status="CANCELLED", delivered_at=AS_OF - timedelta(days=1))
    res = evaluate_refund_eligibility(
        cancelled, user_id="U-1", reason_code="quality", items=_req(qty=1), as_of=AS_OF, policy=POLICY,
    )
    assert res.error_code == ErrorCode.ORDER_CANCELLED
    paid = _order(status="PAID")
    for qty in (0, -1, 3):
        r = evaluate_refund_eligibility(
            paid, user_id="U-1", reason_code="quality", items=_req(qty=qty), as_of=AS_OF, policy=POLICY,
        )
        assert r.error_code == ErrorCode.INVALID_QUANTITY, qty
    done = _order(delivered_at=AS_OF - timedelta(days=1), items=(_item(qty=1, returned=1),))
    r = evaluate_refund_eligibility(
        done, user_id="U-1", reason_code="quality", items=_req(qty=1), as_of=AS_OF, policy=POLICY,
    )
    assert r.error_code == ErrorCode.ALREADY_REFUNDED


def test_no_reason_rules_category_opened_window_and_15_day_window():
    delivered = AS_OF - timedelta(days=1)
    final_sale = _order(delivered_at=delivered, items=(_item(final_sale=True),))
    r = evaluate_refund_eligibility(
        final_sale, user_id="U-1", reason_code="no_reason", items=_req(), as_of=AS_OF, policy=POLICY,
    )
    assert r.error_code == ErrorCode.INELIGIBLE_CATEGORY
    cross = _order(delivered_at=delivered, items=(_item(cross_border=True),))
    r = evaluate_refund_eligibility(
        cross, user_id="U-1", reason_code="no_reason", items=_req(), as_of=AS_OF, policy=POLICY,
    )
    assert r.error_code == ErrorCode.INELIGIBLE_CATEGORY
    opened = _order(delivered_at=delivered, items=(_item(opened=True),))
    r = evaluate_refund_eligibility(
        opened, user_id="U-1", reason_code="no_reason", items=_req(), as_of=AS_OF, policy=POLICY,
    )
    assert r.error_code == ErrorCode.OPENED_NO_REASON
    # no_reason window is 7 days; quality window is 15 days.
    old = AS_OF - timedelta(days=10)
    order = _order(delivered_at=old)
    assert evaluate_refund_eligibility(
        order, user_id="U-1", reason_code="no_reason", items=_req(), as_of=AS_OF, policy=POLICY,
    ).error_code == ErrorCode.OUT_OF_WINDOW
    assert evaluate_refund_eligibility(
        order, user_id="U-1", reason_code="quality", items=_req(), as_of=AS_OF, policy=POLICY,
    ).eligible is True
    # final_sale uses 7-day window even for quality reason.
    final_old = _order(delivered_at=old, items=(_item(final_sale=True),))
    assert evaluate_refund_eligibility(
        final_old, user_id="U-1", reason_code="quality", items=_req(), as_of=AS_OF, policy=POLICY,
    ).error_code == ErrorCode.OUT_OF_WINDOW
    very_old = _order(delivered_at=AS_OF - timedelta(days=16))
    assert evaluate_refund_eligibility(
        very_old, user_id="U-1", reason_code="quality", items=_req(), as_of=AS_OF, policy=POLICY,
    ).error_code == ErrorCode.OUT_OF_WINDOW


def test_unshipped_paid_requires_whole_order_and_refunds_freight_with_merchant_fault():
    items = (_item(1, 1, qty=1, price=1000), _item(2, 2, qty=1, price=2000))
    order = _order(status="PAID", items=items, freight=500)
    partial = evaluate_refund_eligibility(
        order, user_id="U-1", reason_code="quality", items=_req(1, 1), as_of=AS_OF, policy=POLICY,
    )
    assert partial.eligible is False and partial.error_code == ErrorCode.PARTIAL_REFUND_NOT_ALLOWED
    whole_req = [RefundItemRequest(1, 1), RefundItemRequest(2, 1)]
    calc = calculate_refund(
        order, user_id="U-1", reason_code="quality", items=whole_req, as_of=AS_OF, policy=POLICY,
    )
    assert calc.goods_refund_cents == 3000
    assert calc.freight_refund_cents == 500
    assert calc.requested_total_cents == 3500
    # no_reason whole-order refund does not include freight.
    no_reason_items = (_item(1, 1, qty=1, price=1000),)
    no_reason_order = _order(status="PAID", items=no_reason_items, freight=500)
    calc2 = calculate_refund(
        no_reason_order, user_id="U-1", reason_code="no_reason",
        items=[RefundItemRequest(1, 1)], as_of=AS_OF, policy=POLICY,
    )
    assert calc2.freight_refund_cents == 0
    assert calc2.requested_total_cents == 1000


def test_half_up_discount_allocation_and_line_refund_exact():
    # 3 items, discount_share 100 -> q=1 alloc half_up(100/3)=33; line=3333-33=3300
    item = _item(1, 1, qty=3, price=3333, discount=100)
    order = _order(delivered_at=AS_OF - timedelta(days=1), items=(item,))
    calc = calculate_refund(
        order, user_id="U-1", reason_code="quality",
        items=[RefundItemRequest(1, 1)], as_of=AS_OF, policy=POLICY,
    )
    line = calc.lines[0]
    assert line.discount_alloc_cents == 33
    assert line.goods_refund_cents == 3300
    assert calc.requested_total_cents == 3300
    assert calc.remaining_before_cents == order.paid_amount_cents


def test_amount_exceeds_paid_accounts_for_prior_refunds():
    item = _item(1, 1, qty=1, price=5000)
    order = _order(delivered_at=AS_OF - timedelta(days=1), items=(item,))
    raised = pytest.raises(AppError)
    with raised as err:
        calculate_refund(
            order, user_id="U-1", reason_code="quality",
            items=[RefundItemRequest(1, 1)], as_of=AS_OF, policy=POLICY, refunded_cents=1000,
        )
    assert err.value.code == ErrorCode.AMOUNT_EXCEEDS_PAID


def test_risk_tier_r1_vs_r2():
    assert assess_refund_risk("quality", 9999, POLICY) == ("R1", "user_confirm")
    assert assess_refund_risk("quality", 10000, POLICY) == ("R1", "user_confirm")
    assert assess_refund_risk("quality", 10001, POLICY) == ("R2", "approver_decision")
    assert assess_refund_risk("no_reason", 100, POLICY) == ("R2", "approver_decision")


def _addr(recipient="张三", phone="13800000000", province="SD", city="济南", district="城区", detail="路1号"):
    return Address(recipient=recipient, phone=phone, province=province, city=city, district=district, detail=detail)


REGIONS = {("SD", "济南", "城区"), ("SD", "青岛", "城区"), ("GD", "深圳", "城区")}


def test_address_change_rules_and_errors():
    base = _addr()
    order = _order(status="PAID")
    allowed = evaluate_address_change(
        order, user_id="U-1", current_address=base,
        new_address=_addr(city="青岛", detail="新地址1号"),
        serviceable_regions=REGIONS, policy=POLICY,
    )
    assert allowed.allowed is True
    assert (allowed.risk_tier, allowed.requires_gate) == ("R1", "user_confirm")
    shipped = _order(status="SHIPPED", shipped_at=AS_OF - timedelta(hours=1))
    assert evaluate_address_change(
        shipped, user_id="U-1", current_address=base,
        new_address=_addr(city="青岛"), serviceable_regions=REGIONS, policy=POLICY,
    ).error_code == ErrorCode.SHIPPED_CANNOT_CHANGE
    second = _order(status="PAID", changed=1)
    assert evaluate_address_change(
        second, user_id="U-1", current_address=base,
        new_address=_addr(city="青岛"), serviceable_regions=REGIONS, policy=POLICY,
    ).error_code == ErrorCode.SECOND_CHANGE_FORBIDDEN
    out = evaluate_address_change(
        order, user_id="U-1", current_address=base,
        new_address=_addr(city="北京"), serviceable_regions=REGIONS, policy=POLICY,
    )
    assert out.error_code == ErrorCode.OUT_OF_SERVICE_AREA
    same = evaluate_address_change(
        order, user_id="U-1", current_address=base,
        new_address=_addr(), serviceable_regions=REGIONS, policy=POLICY,
    )
    assert same.error_code == ErrorCode.SAME_ADDRESS
    bad = evaluate_address_change(
        order, user_id="U-1", current_address=base,
        new_address=_addr(recipient=""), serviceable_regions=REGIONS, policy=POLICY,
    )
    assert bad.error_code == ErrorCode.INVALID_ADDRESS
    wrong_user = evaluate_address_change(
        order, user_id="U-OTHER", current_address=base,
        new_address=_addr(city="青岛"), serviceable_regions=REGIONS, policy=POLICY,
    )
    assert wrong_user.error_code == ErrorCode.OBJECT_NOT_FOUND


def test_parse_address_text_requires_province_city_detail_and_inherits_base_fields():
    base = _addr()
    parsed = parse_address_text("SD-青岛-新地址-1号", base)
    assert (parsed.province, parsed.city, parsed.detail) == ("SD", "青岛", "新地址-1号")
    assert (parsed.recipient, parsed.phone, parsed.district) == (base.recipient, base.phone, base.district)
    with pytest.raises(AppError) as err:
        parse_address_text("bad-address", base)
    assert err.value.code == ErrorCode.INVALID_ADDRESS


def test_policy_parses_seeded_payload_shape():
    payload = {
        "version": "RP-2026-12-v1", "return_window_days": 15, "no_reason_window_days": 7,
        "final_sale_window_days": 7, "r1_threshold_cents": 10000,
        "approval_ttl_minutes": 1440, "apply_window_minutes": 15,
        "max_address_changes_per_order": 1,
        "reasons": ["no_reason", "quality", "damaged", "wrong_item"],
        "final_sale_categories": ["final_sale", "cross_border"],
        "merchant_fault_reasons": ["quality", "damaged", "wrong_item"],
    }
    p = RefundPolicy.from_payload(payload)
    assert p.version == "RP-2026-12-v1" and p.r1_threshold_cents == 10000
    assert p.return_window_days == 15
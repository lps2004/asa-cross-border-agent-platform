# -*- coding: utf-8 -*-
"""DB-backed TradeService: loads orders/policy and evaluates refund/address rules."""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import format_db_iso
from app.rules.aftersales import (
    Address,
    AddressChangeDecision,
    Order,
    OrderItem,
    RefundItemRequest,
    RefundPolicy,
    calculate_refund as rule_calculate_refund,
    evaluate_address_change as rule_evaluate_address_change,
    evaluate_refund_eligibility,
    parse_address_text,
)
from app.rules.common import to_local_naive_datetime

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"


def _default_as_of() -> datetime:
    return to_local_naive_datetime(os.environ.get("ASA_AS_OF", DEFAULT_AS_OF))


def _json_obj(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)):
        return json.loads(value)
    return {}


def _bool(value: Any) -> bool:
    return bool(int(value)) if value is not None else False


class TradeService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _connect(self):
        return business_connect("trade", self.database, autocommit=True, dict_cursor=True)

    @staticmethod
    def _load_policy(cur) -> RefundPolicy:
        cur.execute("SELECT version, payload_json FROM policies WHERE active=1 ORDER BY created_at DESC LIMIT 1")
        row = cur.fetchone()
        if not row:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "active after-sales policy is missing")
        return RefundPolicy.from_payload(_json_obj(row["payload_json"]))

    @staticmethod
    def _fetch_order(cur, order_no: str, user_id: str):
        cur.execute(
            "SELECT o.*, a.recipient, a.phone, a.province, a.city, a.district, a.detail "
            "FROM orders o LEFT JOIN addresses a ON a.id=o.address_id WHERE o.order_no=%s",
            (order_no,),
        )
        row = cur.fetchone()
        if not row or row["customer_id"] != user_id:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "order not found in caller scope")
        cur.execute(
            "SELECT id, line_no, sku, title, category, qty, unit_price_cents, discount_share_cents, "
            "returned_qty, opened, final_sale, cross_border, delivered_at "
            "FROM order_items WHERE order_id=%s ORDER BY line_no",
            (row["id"],),
        )
        item_rows = list(cur.fetchall())
        items = tuple(
            OrderItem(
                item_id=int(r["id"]),
                line_no=int(r["line_no"]),
                qty=int(r["qty"]),
                unit_price_cents=int(r["unit_price_cents"]),
                discount_share_cents=int(r["discount_share_cents"]),
                returned_qty=int(r["returned_qty"]),
                opened=_bool(r["opened"]),
                final_sale=_bool(r["final_sale"]),
                cross_border=_bool(r["cross_border"]),
                category=r["category"],
                delivered_at=r["delivered_at"],
            )
            for r in item_rows
        )
        order = Order(
            order_no=row["order_no"],
            customer_id=row["customer_id"],
            status=row["status"],
            goods_amount_cents=int(row["goods_amount_cents"]),
            freight_cents=int(row["freight_cents"]),
            discount_cents=int(row["discount_cents"]),
            paid_amount_cents=int(row["paid_amount_cents"]),
            items=items,
            shipped_at=row["shipped_at"],
            delivered_at=row["delivered_at"],
            address_changed_count=int(row["address_changed_count"] or 0),
        )
        cur.execute("SELECT COALESCE(SUM(amount_cents), 0) AS total FROM refunds WHERE order_id=%s", (row["id"],))
        refunded = int(cur.fetchone()["total"] or 0)
        address = None
        if row.get("recipient"):
            address = Address(
                recipient=row["recipient"], phone=row["phone"],
                province=row["province"], city=row["city"],
                district=row["district"], detail=row["detail"],
            )
        return order, row, item_rows, address, refunded

    def get_order(self, order_no: str, user_id: str, *, as_of: datetime | str | None = None) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                order, row, item_rows, address, refunded = self._fetch_order(cur, order_no, user_id)
        finally:
            conn.close()
        return {
            "order_no": order.order_no,
            "customer_id": order.customer_id,
            "status": order.status,
            "goods_amount_cents": order.goods_amount_cents,
            "freight_cents": order.freight_cents,
            "discount_cents": order.discount_cents,
            "paid_amount_cents": order.paid_amount_cents,
            "refunded_cents": refunded,
            "paid_at": format_db_iso(row["paid_at"]),
            "shipped_at": format_db_iso(row["shipped_at"]),
            "delivered_at": format_db_iso(row["delivered_at"]),
            "address_changed_count": order.address_changed_count,
            "address": address.as_dict() if address else None,
            "items": [
                {
                    "item_id": int(r["id"]),
                    "line_no": int(r["line_no"]),
                    "sku": r["sku"],
                    "title": r["title"],
                    "category": r["category"],
                    "qty": int(r["qty"]),
                    "unit_price_cents": int(r["unit_price_cents"]),
                    "discount_share_cents": int(r["discount_share_cents"]),
                    "returned_qty": int(r["returned_qty"]),
                    "opened": _bool(r["opened"]),
                    "final_sale": _bool(r["final_sale"]),
                    "cross_border": _bool(r["cross_border"]),
                    "delivered_at": format_db_iso(r["delivered_at"]),
                }
                for r in item_rows
            ],
            "citations": [
                f"order:{order.order_no}:status",
                f"order:{order.order_no}:shipping_address",
            ],
        }

    @staticmethod
    def _requests(items: Iterable[dict[str, Any] | RefundItemRequest]) -> list[RefundItemRequest]:
        result: list[RefundItemRequest] = []
        for item in items:
            if isinstance(item, RefundItemRequest):
                result.append(item)
                continue
            if not isinstance(item, dict):
                raise AppError(ErrorCode.INVALID_QUANTITY, "refund item must be an object")
            try:
                item_id = int(item["item_id"])
                qty = int(item.get("qty", 1))
            except (KeyError, TypeError, ValueError) as exc:
                raise AppError(ErrorCode.INVALID_QUANTITY, "invalid refund item") from exc
            result.append(RefundItemRequest(item_id=item_id, qty=qty))
        return result

    def evaluate_refund_policy(
        self,
        order_no: str,
        user_id: str,
        reason_code: str,
        items: Iterable[dict[str, Any] | RefundItemRequest],
        *,
        as_of: datetime | str | None = None,
    ) -> dict[str, Any]:
        as_of_dt = as_of if as_of is not None else _default_as_of()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                policy = self._load_policy(cur)
                order, _row, _items, _addr, _refunded = self._fetch_order(cur, order_no, user_id)
        finally:
            conn.close()
        decision = evaluate_refund_eligibility(
            order, user_id=user_id, reason_code=reason_code,
            items=self._requests(items), as_of=as_of_dt, policy=policy,
        )
        result = decision.to_dict()
        result.update({
            "order_no": order_no,
            "policy_version": policy.version,
            "citations": [
                f"order:{order_no}:status",
                f"refund_policy:{policy.version}:eligibility",
            ],
        })
        return result

    def calculate_refund(
        self,
        order_no: str,
        user_id: str,
        reason_code: str,
        items: Iterable[dict[str, Any] | RefundItemRequest],
        *,
        as_of: datetime | str | None = None,
    ) -> dict[str, Any]:
        as_of_dt = as_of if as_of is not None else _default_as_of()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                policy = self._load_policy(cur)
                order, _row, _items, _addr, refunded = self._fetch_order(cur, order_no, user_id)
        finally:
            conn.close()
        calc = rule_calculate_refund(
            order, user_id=user_id, reason_code=reason_code,
            items=self._requests(items), as_of=as_of_dt, policy=policy,
            refunded_cents=refunded,
        )
        result = calc.to_dict()
        result.update({
            "citations": [
                f"order:{order_no}:status",
                "calc:requested_total_cents",
            ],
        })
        return result

    def evaluate_address_change(
        self,
        order_no: str,
        user_id: str,
        new_address: dict[str, Any] | str,
        *,
        as_of: datetime | str | None = None,
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                policy = self._load_policy(cur)
                order, _row, _items, current, _refunded = self._fetch_order(cur, order_no, user_id)
                cur.execute("SELECT province, city, district FROM serviceable_regions")
                regions = {(r["province"], r["city"], r["district"]) for r in cur.fetchall()}
        finally:
            conn.close()
        parsed: Address | None = None
        if isinstance(new_address, str):
            if current is None:
                decision = AddressChangeDecision(False, ErrorCode.INVALID_ADDRESS, "current address is missing")
            else:
                try:
                    parsed = parse_address_text(new_address, current)
                except AppError as exc:
                    decision = AddressChangeDecision(False, exc.code, exc.message)
                else:
                    decision = rule_evaluate_address_change(
                        order, user_id=user_id, current_address=current, new_address=parsed,
                        serviceable_regions=regions, policy=policy,
                    )
        elif isinstance(new_address, dict):
            fields = ("recipient", "phone", "province", "city", "district", "detail")
            if all(isinstance(new_address.get(k), str) and new_address.get(k).strip() for k in fields):
                parsed = Address(**{k: new_address[k].strip() for k in fields})
                decision = rule_evaluate_address_change(
                    order, user_id=user_id, current_address=current, new_address=parsed,
                    serviceable_regions=regions, policy=policy,
                )
            else:
                decision = AddressChangeDecision(False, ErrorCode.INVALID_ADDRESS, "address fields are incomplete")
        else:
            decision = AddressChangeDecision(False, ErrorCode.INVALID_ADDRESS, "invalid address input")
        result = decision.to_dict()
        result.update({
            "order_no": order_no,
            "policy_version": policy.version,
            "citations": [
                f"order:{order_no}:status",
                f"order:{order_no}:shipping_address",
            ],
        })
        return result
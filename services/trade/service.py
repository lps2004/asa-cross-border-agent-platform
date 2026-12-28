# -*- coding: utf-8 -*-
"""DB-backed TradeService: loads orders/policy and evaluates refund/address rules."""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, format_db_iso, now_db, sha256_hex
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

    # ------------------------------------------------------------------ M4
    @staticmethod
    def _tx_now(now: datetime | None) -> datetime:
        if now is None:
            return now_db()
        return now.replace(tzinfo=None) if now.tzinfo is not None else now

    @staticmethod
    def _next_seq(cur, name: str) -> int:
        cur.execute("SELECT seq_value FROM sequences WHERE name=%s FOR UPDATE", (name,))
        row = cur.fetchone()
        if row is None:
            cur.execute("INSERT INTO sequences (name, seq_value) VALUES (%s, 1)", (name,))
            return 1
        seq = int(row["seq_value"]) + 1
        cur.execute("UPDATE sequences SET seq_value=%s WHERE name=%s", (seq, name))
        return seq

    @staticmethod
    def _audit(
        cur,
        *,
        at: datetime,
        action: str,
        target: str,
        idempotency_key: str | None,
        args_digest: str,
        result: str,
        error_code: str | None = None,
        snapshot_version: int | None = None,
        detail: dict[str, Any] | None = None,
        operator: str | None = None,
        via: str = "after_sales_agent",
    ) -> None:
        cur.execute(
            "INSERT INTO audit_log (at, actor, on_behalf_of, via, action, target, idempotency_key, "
            " args_digest, result, error_code, snapshot_version, detail_json) "
            "VALUES (%s,'trade_service',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                at, operator, via, action, target, idempotency_key, args_digest, result,
                error_code, snapshot_version,
                canonical_json(detail) if detail is not None else None,
            ),
        )

    @staticmethod
    def _normalize_db_lines(calc_lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "item_id": int(l["item_id"]),
                "qty": int(l["qty"]),
                "unit_price_cents": int(l["unit_price_cents"]),
                "discount_alloc_cents": int(l["discount_alloc_cents"]),
                "line_refund_cents": int(l["goods_refund_cents"]),
            }
            for l in calc_lines
        ]

    @staticmethod
    def _decision_error(decision: dict[str, Any], default: ErrorCode = ErrorCode.INVALID_ARGUMENT) -> AppError:
        code_text = str(decision.get("error_code") or "")
        try:
            code = ErrorCode(code_text)
        except ValueError:
            code = default
        return AppError(code, str(decision.get("message") or code_text or code.value))

    def policy_payload(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                policy = self._load_policy(cur)
        finally:
            conn.close()
        return policy.to_payload()

    @staticmethod
    def _snapshot_from_cur(cur, order_no: str, user_id: str) -> dict[str, Any]:
        order, row, item_rows, address, refunded = TradeService._fetch_order(cur, order_no, user_id)
        payload = {
            "order_no": order.order_no,
            "customer_id": order.customer_id,
            "status": order.status,
            "goods_amount_cents": order.goods_amount_cents,
            "freight_cents": order.freight_cents,
            "discount_cents": order.discount_cents,
            "paid_amount_cents": order.paid_amount_cents,
            "paid_at": format_db_iso(row["paid_at"]),
            "shipped_at": format_db_iso(row["shipped_at"]),
            "delivered_at": format_db_iso(row["delivered_at"]),
            "address_id": int(row["address_id"]),
            "address_changed_count": int(row["address_changed_count"] or 0),
            "address": address.as_dict() if address else None,
            "snapshot_version": int(row["snapshot_version"]),
            "refunded_cents": int(refunded),
            "items": [
                {
                    "item_id": int(r["id"]),
                    "line_no": int(r["line_no"]),
                    "sku": r["sku"],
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
        }
        return {
            "snapshot_version": int(row["snapshot_version"]),
            "snapshot_hash": sha256_hex(canonical_json(payload)),
            "payload": payload,
        }

    def order_snapshot(self, order_no: str, user_id: str) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                snap = self._snapshot_from_cur(cur, order_no, user_id)
        finally:
            conn.close()
        return snap

    def _reject_audit(
        self, *, at: datetime, action: str, change_id: str, args_digest: str,
        error_code: str, snapshot_version: int | None, operator: str | None, message: str,
    ) -> None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._audit(
                    cur, at=at, action=action, target=change_id, idempotency_key=change_id,
                    args_digest=args_digest, result="REJECTED", error_code=error_code,
                    snapshot_version=snapshot_version, detail={"message": message[:200]},
                    operator=operator,
                )
        finally:
            conn.close()

    def _existing_execution(self, cur, change_id: str):
        cur.execute(
            "SELECT idempotency_key, kind, order_id, request_hash, receipt_json, created_at "
            "FROM executions WHERE idempotency_key=%s",
            (change_id,),
        )
        return cur.fetchone()

    def execute_refund(
        self,
        change_id: str,
        payload: dict[str, Any],
        *,
        operator: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """T6: idempotent append-only refund with server-side revalidation."""
        now = self._tx_now(now)
        payload = dict(payload)
        request_hash = sha256_hex(canonical_json(payload))
        order_no = str(payload.get("order_no") or "")
        user_id = str(payload.get("user_id") or "")
        reason_code = str(payload.get("reason_code") or "")
        items = list(payload.get("items") or [])
        before_version = int(payload.get("order_snapshot_version") or 0)
        as_of = payload.get("as_of") or payload.get("order_snapshot_as_of") or DEFAULT_AS_OF
        conn = business_connect("trade", self.database, autocommit=False, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                existing = self._existing_execution(cur, change_id)
                if existing is not None:
                    if existing["kind"] == "refund" and existing["request_hash"] == request_hash:
                        receipt = _json_obj(existing["receipt_json"])
                        conn.commit()
                        return {"state": "SUCCEEDED", "reused": True, "receipt": receipt, "request_hash": request_hash}
                    self._audit(
                        cur, at=now, action="refund.create", target=change_id,
                        idempotency_key=change_id, args_digest=request_hash, result="CONFLICT",
                        error_code=ErrorCode.IDEMPOTENCY_CONFLICT.value,
                        snapshot_version=before_version, operator=operator,
                    )
                    conn.commit()
                    raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "same idempotency key with different payload")

                policy = self._load_policy(cur)
                if str(payload.get("policy_version") or "") != policy.version:
                    raise AppError(ErrorCode.APPROVAL_MISMATCH, "after-sales policy version changed after stage")
                order, row, item_rows, _address, refunded = self._fetch_order(cur, order_no, user_id)
                snap = self._snapshot_from_cur(cur, order_no, user_id)
                if snap["snapshot_hash"] != str(payload.get("order_snapshot_hash") or ""):
                    raise AppError(ErrorCode.SNAPSHOT_CHANGED, "order snapshot changed after stage")

                eligibility = evaluate_refund_eligibility(
                    order, user_id=user_id, reason_code=reason_code,
                    items=self._requests(items), as_of=as_of, policy=policy,
                )
                if not eligibility.eligible:
                    raise self._decision_error(eligibility.to_dict())
                calc = rule_calculate_refund(
                    order, user_id=user_id, reason_code=reason_code,
                    items=self._requests(items), as_of=as_of, policy=policy,
                    refunded_cents=refunded,
                )
                calc_dict = calc.to_dict()
                db_lines = self._normalize_db_lines(calc_dict["lines"])
                if (
                    str(payload.get("calc_id") or "") != calc.calc_id
                    or payload.get("requested_total_cents") is None
                    or int(payload["requested_total_cents"]) != int(calc.requested_total_cents)
                    or payload.get("goods_refund_cents") is None
                    or int(payload["goods_refund_cents"]) != int(calc.goods_refund_cents)
                    or payload.get("freight_refund_cents") is None
                    or int(payload["freight_refund_cents"]) != int(calc.freight_refund_cents)
                    or list(payload.get("lines") or []) != db_lines
                ):
                    raise AppError(ErrorCode.APPROVAL_MISMATCH, "frozen refund payload no longer matches policy calculation")
                if calc.requested_total_cents <= 0:
                    raise AppError(ErrorCode.INVALID_QUANTITY, "refund amount must be positive")

                date_tag = now.strftime("%Y%m%d")
                seq = self._next_seq(cur, f"rf:{date_tag}")
                refund_no = f"RF-{date_tag}-{seq:04d}"
                cur.execute(
                    "INSERT INTO refunds (refund_no, idempotency_key, order_id, goods_refund_cents, "
                    " freight_refund_cents, amount_cents, lines_json, reason_code, policy_version, "
                    " snapshot_version, request_hash, operator, via, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'after_sales_agent',%s)",
                    (
                        refund_no, change_id, int(row["id"]), int(calc.goods_refund_cents),
                        int(calc.freight_refund_cents), int(calc.requested_total_cents),
                        canonical_json(db_lines), reason_code, policy.version, before_version,
                        request_hash, operator, now,
                    ),
                )
                for item in items:
                    cur.execute(
                        "UPDATE order_items SET returned_qty = returned_qty + %s "
                        "WHERE id=%s AND order_id=%s AND returned_qty + %s <= qty",
                        (int(item["qty"]), int(item["item_id"]), int(row["id"]), int(item["qty"])),
                    )
                    if cur.rowcount != 1:
                        raise AppError(ErrorCode.INVALID_QUANTITY, "returned_qty would exceed qty")
                cur.execute(
                    "UPDATE orders SET snapshot_version = snapshot_version + 1, updated_at=%s WHERE id=%s",
                    (now, int(row["id"])),
                )
                after_version = before_version + 1
                receipt = {
                    "change_id": change_id,
                    "idempotency_key": change_id,
                    "action": "refund",
                    "write_actions": ["refund"],
                    "refund_no": refund_no,
                    "order_no": order_no,
                    "reason_code": reason_code,
                    "goods_refund_cents": int(calc.goods_refund_cents),
                    "freight_refund_cents": int(calc.freight_refund_cents),
                    "amount_cents": int(calc.requested_total_cents),
                    "lines": db_lines,
                    "policy_version": policy.version,
                    "order_snapshot_before": before_version,
                    "order_snapshot_after": after_version,
                    "request_hash": request_hash,
                }
                cur.execute(
                    "INSERT INTO executions (idempotency_key, kind, order_id, request_hash, "
                    " receipt_json, created_at) VALUES (%s,'refund',%s,%s,%s,%s)",
                    (change_id, int(row["id"]), request_hash, canonical_json(receipt), now),
                )
                self._audit(
                    cur, at=now, action="refund.create", target=change_id,
                    idempotency_key=change_id, args_digest=request_hash, result="SUCCEEDED",
                    snapshot_version=before_version, operator=operator,
                    detail={"refund_no": refund_no, "order_no": order_no, "amount_cents": int(calc.requested_total_cents)},
                )
            conn.commit()
            return {"state": "SUCCEEDED", "reused": False, "receipt": receipt, "request_hash": request_hash}
        except AppError as exc:
            conn.rollback()
            if exc.code != ErrorCode.IDEMPOTENCY_CONFLICT:
                self._reject_audit(
                    at=now, action="refund.create", change_id=change_id, args_digest=request_hash,
                    error_code=exc.code.value, snapshot_version=before_version,
                    operator=operator, message=exc.message,
                )
            raise
        except Exception as exc:
            conn.rollback()
            from pymysql.err import IntegrityError

            if isinstance(exc, IntegrityError):
                conn2 = self._connect()
                try:
                    with conn2.cursor() as cur:
                        row2 = self._existing_execution(cur, change_id)
                finally:
                    conn2.close()
                if row2 is not None and row2["request_hash"] == request_hash:
                    return {
                        "state": "SUCCEEDED", "reused": True,
                        "receipt": _json_obj(row2["receipt_json"]), "request_hash": request_hash,
                    }
                raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "idempotency key conflict") from exc
            raise
        finally:
            conn.close()

    def execute_address_change(
        self,
        change_id: str,
        payload: dict[str, Any],
        *,
        operator: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = self._tx_now(now)
        payload = dict(payload)
        request_hash = sha256_hex(canonical_json(payload))
        order_no = str(payload.get("order_no") or "")
        user_id = str(payload.get("user_id") or "")
        new_addr = payload.get("new_address") or {}
        before_version = int(payload.get("order_snapshot_version") or 0)
        as_of = payload.get("as_of") or DEFAULT_AS_OF
        conn = business_connect("trade", self.database, autocommit=False, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                existing = self._existing_execution(cur, change_id)
                if existing is not None:
                    if existing["kind"] == "address_change" and existing["request_hash"] == request_hash:
                        receipt = _json_obj(existing["receipt_json"])
                        conn.commit()
                        return {"state": "SUCCEEDED", "reused": True, "receipt": receipt, "request_hash": request_hash}
                    self._audit(
                        cur, at=now, action="address_change.create", target=change_id,
                        idempotency_key=change_id, args_digest=request_hash, result="CONFLICT",
                        error_code=ErrorCode.IDEMPOTENCY_CONFLICT.value,
                        snapshot_version=before_version, operator=operator,
                    )
                    conn.commit()
                    raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "same idempotency key with different payload")

                policy = self._load_policy(cur)
                if str(payload.get("policy_version") or "") != policy.version:
                    raise AppError(ErrorCode.APPROVAL_MISMATCH, "after-sales policy version changed after stage")
                order, row, _items, current, _refunded = self._fetch_order(cur, order_no, user_id)
                snap = self._snapshot_from_cur(cur, order_no, user_id)
                if snap["snapshot_hash"] != str(payload.get("order_snapshot_hash") or ""):
                    raise AppError(ErrorCode.SNAPSHOT_CHANGED, "order snapshot changed after stage")
                cur.execute("SELECT province, city, district FROM serviceable_regions")
                regions = {(r["province"], r["city"], r["district"]) for r in cur.fetchall()}
                fields = ("recipient", "phone", "province", "city", "district", "detail")
                if not isinstance(new_addr, dict) or not all(
                    isinstance(new_addr.get(k), str) and new_addr.get(k).strip() for k in fields
                ):
                    raise AppError(ErrorCode.INVALID_ADDRESS, "new_address fields are incomplete")
                parsed = Address(**{k: str(new_addr[k]).strip() for k in fields})
                if current is None:
                    raise AppError(ErrorCode.INVALID_ADDRESS, "current address is missing")
                decision = rule_evaluate_address_change(
                    order, user_id=user_id, current_address=current, new_address=parsed,
                    serviceable_regions=regions, policy=policy,
                )
                if not decision.allowed:
                    raise self._decision_error(decision.to_dict())
                if decision.new_address is not None and decision.new_address.as_dict() != parsed.as_dict():
                    raise AppError(ErrorCode.APPROVAL_MISMATCH, "normalized address drifted from frozen payload")
                if int(row["address_changed_count"] or 0) != int(payload.get("old_address_changed_count") or 0):
                    raise AppError(ErrorCode.APPROVAL_MISMATCH, "address change count drifted")

                old_addr = current.as_dict()
                old_address_id = int(row["address_id"])
                cur.execute(
                    "INSERT INTO addresses (customer_id, recipient, phone, province, city, district, detail, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        row["customer_id"], parsed.recipient, parsed.phone, parsed.province,
                        parsed.city, parsed.district, parsed.detail, now,
                    ),
                )
                new_address_id = int(cur.lastrowid)
                cur.execute(
                    "UPDATE orders SET address_id=%s, address_changed_count=address_changed_count+1, "
                    " snapshot_version=snapshot_version+1, updated_at=%s WHERE id=%s",
                    (new_address_id, now, int(row["id"])),
                )
                date_tag = now.strftime("%Y%m%d")
                seq = self._next_seq(cur, f"ac:{date_tag}")
                change_no = f"AC-{date_tag}-{seq:04d}"
                cur.execute(
                    "INSERT INTO address_changes (change_no, idempotency_key, order_id, old_address_id, "
                    " new_address_id, old_address_json, new_address_json, request_hash, operator, via, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'after_sales_agent',%s)",
                    (
                        change_no, change_id, int(row["id"]), old_address_id, new_address_id,
                        canonical_json(old_addr), canonical_json(parsed.as_dict()),
                        request_hash, operator, now,
                    ),
                )
                after_version = before_version + 1
                receipt = {
                    "change_id": change_id,
                    "idempotency_key": change_id,
                    "action": "address_change",
                    "write_actions": ["address_change"],
                    "change_no": change_no,
                    "order_no": order_no,
                    "old_address_id": old_address_id,
                    "new_address_id": new_address_id,
                    "old_address_json": old_addr,
                    "new_address_json": parsed.as_dict(),
                    "order_snapshot_before": before_version,
                    "order_snapshot_after": after_version,
                    "request_hash": request_hash,
                }
                cur.execute(
                    "INSERT INTO executions (idempotency_key, kind, order_id, request_hash, "
                    " receipt_json, created_at) VALUES (%s,'address_change',%s,%s,%s,%s)",
                    (change_id, int(row["id"]), request_hash, canonical_json(receipt), now),
                )
                self._audit(
                    cur, at=now, action="address_change.create", target=change_id,
                    idempotency_key=change_id, args_digest=request_hash, result="SUCCEEDED",
                    snapshot_version=before_version, operator=operator,
                    detail={"change_no": change_no, "order_no": order_no, "new_address_id": new_address_id},
                )
            conn.commit()
            return {"state": "SUCCEEDED", "reused": False, "receipt": receipt, "request_hash": request_hash}
        except AppError as exc:
            conn.rollback()
            if exc.code != ErrorCode.IDEMPOTENCY_CONFLICT:
                self._reject_audit(
                    at=now, action="address_change.create", change_id=change_id, args_digest=request_hash,
                    error_code=exc.code.value, snapshot_version=before_version,
                    operator=operator, message=exc.message,
                )
            raise
        except Exception as exc:
            conn.rollback()
            from pymysql.err import IntegrityError

            if isinstance(exc, IntegrityError):
                conn2 = self._connect()
                try:
                    with conn2.cursor() as cur:
                        row2 = self._existing_execution(cur, change_id)
                finally:
                    conn2.close()
                if row2 is not None and row2["request_hash"] == request_hash:
                    return {
                        "state": "SUCCEEDED", "reused": True,
                        "receipt": _json_obj(row2["receipt_json"]), "request_hash": request_hash,
                    }
                raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "idempotency key conflict") from exc
            raise
        finally:
            conn.close()

    def get_trade_receipt(self, change_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                row = self._existing_execution(cur, change_id)
        finally:
            conn.close()
        if row is None:
            return None
        receipt = _json_obj(row["receipt_json"])
        receipt["_kind"] = row["kind"]
        receipt["_request_hash"] = row["request_hash"]
        return receipt

    def has_trade_receipt(self, change_id: str) -> bool:
        return self.get_trade_receipt(change_id) is not None

    def verify_trade_change(
        self, change_id: str, action: str, payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(code: str, name: str, ok: bool, detail: Any = None) -> None:
            checks.append({"code": code, "name": name, "ok": bool(ok), "detail": detail})

        payload = payload or {}
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                ex = self._existing_execution(cur, change_id)
                if ex is None:
                    add("V-T01", "trade execution receipt exists", False, "receipt not found")
                    return {"verify_state": "MISMATCH", "checks": checks, "mismatches": ["V-T01"]}
                receipt = _json_obj(ex["receipt_json"])
                if action == "refund":
                    cur.execute("SELECT * FROM refunds WHERE idempotency_key=%s", (change_id,))
                    refunds = list(cur.fetchall())
                    cur.execute(
                        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM refunds WHERE order_id=%s",
                        (int(ex["order_id"]),),
                    )
                    total_refunded = int(cur.fetchone()["total"] or 0)
                    cur.execute("SELECT * FROM orders WHERE id=%s", (int(ex["order_id"]),))
                    order_row = cur.fetchone()
                    cur.execute(
                        "SELECT id, qty, returned_qty FROM order_items WHERE order_id=%s",
                        (int(ex["order_id"]),),
                    )
                    item_rows = {int(r["id"]): r for r in cur.fetchall()}
                    cur.execute(
                        "SELECT COUNT(*) AS c FROM audit_log WHERE target=%s AND action='refund.create' "
                        "AND result='SUCCEEDED'",
                        (change_id,),
                    )
                    audit_ok = int(cur.fetchone()["c"]) >= 1
                    add("V-T01", "refund execution receipt exists", ex["kind"] == "refund" and len(refunds) == 1,
                        {"refunds": len(refunds)})
                    if len(refunds) != 1:
                        return {
                            "verify_state": "MISMATCH", "checks": checks,
                            "mismatches": [c["code"] for c in checks if not c["ok"]],
                        }
                    rf = refunds[0]
                    expected_amount = int(payload.get("requested_total_cents") or receipt["amount_cents"])
                    amount_ok = (
                        int(rf["amount_cents"]) == expected_amount == int(receipt["amount_cents"])
                        and int(rf["goods_refund_cents"]) == int(receipt["goods_refund_cents"])
                        and int(rf["freight_refund_cents"]) == int(receipt["freight_refund_cents"])
                        and int(rf["goods_refund_cents"]) + int(rf["freight_refund_cents"]) == int(rf["amount_cents"])
                    )
                    add("V-T02", "refund amount matches approval and receipt", amount_ok,
                        {"refund": int(rf["amount_cents"]), "expected": expected_amount})
                    db_lines = _json_obj(rf["lines_json"]) if isinstance(rf["lines_json"], (str, bytes)) else rf["lines_json"]
                    try:
                        db_lines = json.loads(rf["lines_json"]) if isinstance(rf["lines_json"], (str, bytes)) else rf["lines_json"]
                    except Exception:
                        db_lines = None
                    lines_ok = db_lines == list(payload.get("lines") or []) and db_lines == list(receipt.get("lines") or [])
                    add("V-T03", "refund lines match frozen payload", lines_ok, {"lines": len(db_lines or [])})
                    returned_ok = True
                    for ln in db_lines or []:
                        item = item_rows.get(int(ln["item_id"]))
                        returned_ok = returned_ok and item is not None and int(item["returned_qty"]) >= int(ln["qty"])
                    add("V-T04", "order_items returned_qty covers refund", returned_ok, None)
                    add("V-T05", "total refunds do not exceed paid amount",
                        order_row is not None and total_refunded <= int(order_row["paid_amount_cents"]),
                        {"total_refunded": total_refunded, "paid": int(order_row["paid_amount_cents"]) if order_row else None})
                    expected_after = int(payload.get("order_snapshot_version") or 0) + 1
                    add("V-T06", "order snapshot_version advanced",
                        order_row is not None and int(order_row["snapshot_version"]) >= expected_after,
                        {"snapshot_version": int(order_row["snapshot_version"]) if order_row else None})
                    add("V-T07", "trade audit log has succeeded entry", audit_ok, None)
                elif action == "address_change":
                    cur.execute("SELECT * FROM address_changes WHERE idempotency_key=%s", (change_id,))
                    rows = list(cur.fetchall())
                    cur.execute("SELECT COUNT(*) AS c FROM address_changes WHERE order_id=%s", (int(ex["order_id"]),))
                    order_change_count = int(cur.fetchone()["c"])
                    cur.execute("SELECT * FROM orders WHERE id=%s", (int(ex["order_id"]),))
                    order_row = cur.fetchone()
                    cur.execute("SELECT * FROM addresses WHERE id=%s", (int(order_row["address_id"]),)) if order_row else None
                    new_addr_row = cur.fetchone() if order_row else None
                    cur.execute(
                        "SELECT COUNT(*) AS c FROM audit_log WHERE target=%s AND action='address_change.create' "
                        "AND result='SUCCEEDED'",
                        (change_id,),
                    )
                    audit_ok = int(cur.fetchone()["c"]) >= 1
                    add("V-T01", "address change receipt exists", ex["kind"] == "address_change" and len(rows) == 1,
                        {"rows": len(rows)})
                    if len(rows) != 1:
                        return {
                            "verify_state": "MISMATCH", "checks": checks,
                            "mismatches": [c["code"] for c in checks if not c["ok"]],
                        }
                    ac = rows[0]
                    payload_addr = payload.get("new_address") or {}
                    db_new = json.loads(ac["new_address_json"]) if isinstance(ac["new_address_json"], (str, bytes)) else ac["new_address_json"]
                    db_old = json.loads(ac["old_address_json"]) if isinstance(ac["old_address_json"], (str, bytes)) else ac["old_address_json"]
                    add("V-T02", "address_changes row matches frozen payload",
                        db_new == payload_addr == receipt.get("new_address_json") and db_old == payload.get("old_address"),
                        None)
                    addr_fields = ("recipient", "phone", "province", "city", "district", "detail")
                    current_new = (
                        {k: new_addr_row[k] for k in addr_fields} if new_addr_row is not None else None
                    )
                    add("V-T03", "order points at new address row",
                        order_row is not None and int(order_row["address_id"]) == int(ac["new_address_id"])
                        and current_new == db_new,
                        {"new_address_id": int(ac["new_address_id"]) if order_row else None})
                    expected_count = int(payload.get("old_address_changed_count") or 0) + 1
                    add("V-T04", "address_changed_count advanced once",
                        order_row is not None and int(order_row["address_changed_count"]) == expected_count
                        and order_change_count == 1,
                        {"address_changed_count": int(order_row["address_changed_count"]) if order_row else None})
                    expected_after = int(payload.get("order_snapshot_version") or 0) + 1
                    add("V-T05", "order snapshot_version advanced",
                        order_row is not None and int(order_row["snapshot_version"]) >= expected_after,
                        {"snapshot_version": int(order_row["snapshot_version"]) if order_row else None})
                    add("V-T06", "address change is single-use per order", order_change_count == 1, None)
                    add("V-T07", "trade audit log has succeeded entry", audit_ok, None)
                else:
                    add("V-T01", "trade execution receipt exists", False, f"unknown action {action}")
        finally:
            conn.close()
        mismatches = [c["code"] for c in checks if not c["ok"]]
        return {
            "verify_state": "OK" if not mismatches else "MISMATCH",
            "checks": checks,
            "mismatches": mismatches,
        }

    def list_trade_receipts(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT e.idempotency_key, e.kind, e.order_id, o.order_no, e.request_hash, "
                    " e.receipt_json, e.created_at FROM executions e LEFT JOIN orders o ON o.id=e.order_id "
                    "ORDER BY e.created_at, e.idempotency_key"
                )
                rows = list(cur.fetchall())
        finally:
            conn.close()
        return [
            {
                "idempotency_key": r["idempotency_key"],
                "kind": r["kind"],
                "order_id": int(r["order_id"]),
                "order_no": r["order_no"],
                "request_hash": r["request_hash"],
                "receipt": _json_obj(r["receipt_json"]),
                "created_at": format_db_iso(r["created_at"]),
            }
            for r in rows
        ]
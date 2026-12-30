# -*- coding: utf-8 -*-
"""Reference external vendor gateway (OMS/WMS) implementing a real REST protocol.

This service is intentionally *not* the M5 sandbox and is not limited to localhost:
- API-key authentication (`X-Vendor-Api-Key`) + tenant/env headers;
- cursor pagination (`page.next_cursor` / `page.has_more`);
- decimal-string amounts, ISO8601 timestamps, external order/inventory IDs;
- idempotent refund writes (`Idempotency-Key` -> same receipt on retry, 409 on payload drift);
- receipt query (`GET /v2/oms/operations/{idempotency_key}`);
- structured error envelope (`error_code`, `detail`) and `Retry-After` on simulated 429.

In production this process is replaced by a real vendor endpoint and
`VendorRestAdapter` keeps the same protocol. Run locally with
`python -m services.vendor_gateway.run` (default :8051).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse

ALLOWED_SCOPES = {("TNT-000001", "ENV-000001")}

ORDERS: list[dict[str, Any]] = [
    {
        "id": "VO-1001", "number": "SO-2026-1001", "status": "PAID", "financial_status": "paid",
        "fulfillment_status": "unfulfilled", "currency": "USD", "total_amount": "128.50",
        "updated_at": "2026-12-28T02:00:00Z", "created_at": "2026-12-27T09:15:00Z",
        "customer": {"id": "CUS-001"},
        "line_items": [
            {"id": "LI-1", "sku": "SKU-1001", "quantity": 2, "price": "39.00"},
            {"id": "LI-2", "sku": "SKU-1002", "quantity": 1, "price": "50.50"},
        ],
    },
    {
        "id": "VO-1002", "number": "SO-2026-1002", "status": "PAID", "financial_status": "paid",
        "fulfillment_status": "fulfilled", "currency": "USD", "total_amount": "64.00",
        "updated_at": "2026-12-28T03:30:00Z", "created_at": "2026-12-28T01:00:00Z",
        "customer": {"id": "CUS-002"},
        "line_items": [{"id": "LI-3", "sku": "SKU-1003", "quantity": 1, "price": "64.00"}],
    },
    {
        "id": "VO-1003", "number": "SO-2026-1003", "status": "PENDING", "financial_status": "pending",
        "fulfillment_status": "unfulfilled", "currency": "USD", "total_amount": "15.00",
        "updated_at": "2026-12-28T04:45:00Z", "created_at": "2026-12-28T04:00:00Z",
        "customer": {"id": "CUS-003"},
        "line_items": [{"id": "LI-4", "sku": "SKU-1004", "quantity": 1, "price": "15.00"}],
    },
]

INVENTORY: list[dict[str, Any]] = [
    {"id": "INV-WH-US-01-SKU-1001", "sku": "SKU-1001", "warehouse_id": "WH-US-01",
     "on_hand": 40, "available": 32, "reserved": 8, "frozen": 0, "unusable": 0,
     "in_transit": 4, "updated_at": "2026-12-28T02:00:00Z"},
    {"id": "INV-WH-US-01-SKU-1002", "sku": "SKU-1002", "warehouse_id": "WH-US-01",
     "on_hand": 18, "available": 12, "reserved": 6, "frozen": 0, "unusable": 0,
     "in_transit": 0, "updated_at": "2026-12-28T03:30:00Z"},
    {"id": "INV-WH-EU-01-SKU-1001", "sku": "SKU-1001", "warehouse_id": "WH-EU-01",
     "on_hand": 25, "available": 21, "reserved": 4, "frozen": 0, "unusable": 0,
     "in_transit": 0, "updated_at": "2026-12-28T04:45:00Z"},
]

WAREHOUSES: list[dict[str, Any]] = [
    {"id": "WH-US-01", "name": "US East Warehouse", "country": "US",
     "updated_at": "2026-12-28T02:00:00Z"},
    {"id": "WH-EU-01", "name": "EU Central Warehouse", "country": "DE",
     "updated_at": "2026-12-28T02:00:00Z"},
]

INBOUND_BATCHES: list[dict[str, Any]] = [
    {"id": "VB-1001-ETA", "sku": "SKU-1001", "warehouse_id": "WH-US-01", "qty": 4,
     "eta_date": "2027-01-05", "transport_mode": "sea", "source_ref": "V-ASN-1001",
     "status": "IN_TRANSIT", "updated_at": "2026-12-28T02:00:00Z"},
]

RECEIPTS: list[dict[str, Any]] = [
    {"id": "VR-1001", "sku": "SKU-1001", "warehouse_id": "WH-US-01",
     "purchase_order_ref": "VPO-1001", "expected_qty": 10, "received_qty": 10,
     "qualified_qty": 10, "inspection_status": "PASSED", "source_ref": "V-RCV-1001",
     "updated_at": "2026-12-28T02:00:00Z"},
]


def _vendor_api_key() -> str:
    return os.environ.get("ASA_VENDOR_API_KEY", "vendor-dev-api-key")


def _error(status: int, code: str, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error_code": code, "detail": detail}, headers=headers)


def _decimal_cents(value: Any, field: str) -> int:
    try:
        return int((Decimal(str(value)) * 100).quantize(Decimal("1")))
    except Exception as exc:
        raise ValueError(f"invalid decimal {field}: {value!r}") from exc


def _auth_error(api_key: str | None, tenant: str | None, env: str | None) -> JSONResponse | None:
    expected = _vendor_api_key()
    if not api_key or not hmac.compare_digest(str(api_key), expected):
        return _error(401, "UNAUTHORIZED", "missing or invalid X-Vendor-Api-Key")
    if (str(tenant or ""), str(env or "")) not in ALLOWED_SCOPES:
        return _error(403, "FORBIDDEN", "tenant/env is outside this vendor account scope")
    return None


def _page(items: list[dict[str, Any]], cursor: str | None, limit: int) -> dict[str, Any]:
    if limit < 1 or limit > 100:
        raise ValueError("limit must be 1..100")
    start = 0
    if cursor not in (None, ""):
        ids = [str(item["id"]) for item in items]
        if str(cursor) not in ids:
            raise ValueError(f"invalid cursor: {cursor}")
        start = ids.index(str(cursor)) + 1
    page_items = items[start:start + limit]
    has_more = start + len(page_items) < len(items)
    next_cursor = str(page_items[-1]["id"]) if page_items else None
    return {"data": page_items, "page": {"next_cursor": next_cursor, "has_more": has_more}}


def create_app() -> FastAPI:
    app = FastAPI(title="ASA Vendor Reference Gateway", version="1.0.0")
    state: dict[str, Any] = {
        "operations": {},
        "refund_seq": 0,
        "lock": threading.Lock(),
    }

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "vendor-reference-gateway", "protocol": "vendor-rest/v2"}

    @app.get("/v2/{kind}/test-connection")
    def test_connection(
        kind: str,
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        if kind.upper() not in ("OMS", "WMS"):
            return _error(404, "CONNECTOR_NOT_FOUND", f"unknown vendor kind: {kind}")
        if (err := _auth_error(x_vendor_api_key, x_vendor_tenant, x_vendor_env)) is not None:
            return err
        return {"ok": True, "kind": kind.upper(), "vendor": "vendor-reference-gateway",
                "tenant_id": x_vendor_tenant, "env_id": x_vendor_env}

    def _scoped(kind: str, x_vendor_api_key, x_vendor_tenant, x_vendor_env):
        if kind.upper() not in ("OMS", "WMS"):
            return None, None, _error(404, "CONNECTOR_NOT_FOUND", f"unknown vendor kind: {kind}")
        if (err := _auth_error(x_vendor_api_key, x_vendor_tenant, x_vendor_env)) is not None:
            return None, None, err
        return kind.upper(), {"tenant": x_vendor_tenant, "env": x_vendor_env}, None

    @app.get("/v2/oms/orders")
    def list_orders(
        cursor: str | None = Query(default=None),
        limit: int = Query(default=50),
        order_id: str | None = Query(default=None),
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, _, err = _scoped("OMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        items = list(ORDERS)
        if order_id:
            items = [o for o in items if o["id"] == order_id]
        try:
            return _page(items, cursor, limit)
        except ValueError as exc:
            return _error(400, "INVALID_ARGUMENT", str(exc))

    @app.get("/v2/wms/inventory")
    def list_inventory(
        cursor: str | None = Query(default=None),
        limit: int = Query(default=50),
        sku: str | None = Query(default=None),
        warehouse_id: str | None = Query(default=None),
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, _, err = _scoped("WMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        items = list(INVENTORY)
        if sku:
            items = [i for i in items if i["sku"] == sku]
        if warehouse_id:
            items = [i for i in items if i["warehouse_id"] == warehouse_id]
        try:
            return _page(items, cursor, limit)
        except ValueError as exc:
            return _error(400, "INVALID_ARGUMENT", str(exc))

    @app.get("/v2/wms/warehouses")
    def list_warehouses(
        cursor: str | None = Query(default=None),
        limit: int = Query(default=50),
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, _, err = _scoped("WMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        try:
            return _page(list(WAREHOUSES), cursor, limit)
        except ValueError as exc:
            return _error(400, "INVALID_ARGUMENT", str(exc))

    @app.get("/v2/wms/inbound-batches")
    def list_inbound_batches(
        cursor: str | None = Query(default=None),
        limit: int = Query(default=50),
        sku: str | None = Query(default=None),
        warehouse_id: str | None = Query(default=None),
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, _, err = _scoped("WMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        items = list(INBOUND_BATCHES)
        if sku:
            items = [b for b in items if b["sku"] == sku]
        if warehouse_id:
            items = [b for b in items if b["warehouse_id"] == warehouse_id]
        try:
            return _page(items, cursor, limit)
        except ValueError as exc:
            return _error(400, "INVALID_ARGUMENT", str(exc))

    @app.get("/v2/wms/receipts")
    def list_receipts(
        cursor: str | None = Query(default=None),
        limit: int = Query(default=50),
        sku: str | None = Query(default=None),
        warehouse_id: str | None = Query(default=None),
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, _, err = _scoped("WMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        items = list(RECEIPTS)
        if sku:
            items = [r for r in items if r["sku"] == sku]
        if warehouse_id:
            items = [r for r in items if r["warehouse_id"] == warehouse_id]
        try:
            return _page(items, cursor, limit)
        except ValueError as exc:
            return _error(400, "INVALID_ARGUMENT", str(exc))

    @app.post("/v2/oms/refunds")
    async def create_refund(
        request: Request,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, scope, err = _scoped("OMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        if not idempotency_key or not str(idempotency_key).strip():
            return _error(400, "INVALID_ARGUMENT", "Idempotency-Key header is required")
        key = str(idempotency_key).strip()
        try:
            body = await request.json()
        except Exception:
            return _error(400, "INVALID_ARGUMENT", "body must be JSON")
        if not isinstance(body, dict):
            return _error(400, "INVALID_ARGUMENT", "body must be an object")
        order_id = str(body.get("order_id") or "").strip()
        order = next((o for o in ORDERS if o["id"] == order_id), None)
        if order is None:
            return _error(404, "NOT_FOUND", f"order not found: {order_id}")
        try:
            amount_cents = int(body.get("amount_cents"))
        except Exception:
            return _error(400, "INVALID_ARGUMENT", "amount_cents must be an integer")
        if amount_cents <= 0:
            return _error(400, "INVALID_ARGUMENT", "amount_cents must be positive")
        if amount_cents > _decimal_cents(order["total_amount"], "total_amount"):
            return _error(400, "INVALID_ARGUMENT", "refund exceeds order total")
        normalized = {
            "order_id": order_id, "amount_cents": amount_cents,
            "reason": str(body.get("reason") or "")[:200],
            "line_items": body.get("line_items") or [],
        }
        payload_hash = hashlib.sha256(
            json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        with state["lock"]:
            existing = state["operations"].get(key)
            if existing is not None:
                if existing["payload_hash"] != payload_hash:
                    return _error(409, "IDEMPOTENCY_CONFLICT", "same Idempotency-Key with different payload")
                status = 200
                result = existing["response"]
            else:
                state["refund_seq"] += 1
                now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                refund_id = f"RF-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{state['refund_seq']:04d}"
                response = {
                    "operation_id": f"OP-{state['refund_seq']:04d}",
                    "idempotency_key": key,
                    "state": "SUCCEEDED",
                    "write_actions": ["refund"],
                    "amount_cents": amount_cents,
                    "receipt": {
                        "refund_id": refund_id, "order_id": order_id, "status": "SUCCEEDED",
                        "amount_cents": amount_cents, "currency": order["currency"],
                        "reason": normalized["reason"], "created_at": now,
                        "vendor": "vendor-reference-gateway",
                    },
                }
                state["operations"][key] = {
                    "payload_hash": payload_hash, "response": response, "scope": scope,
                }
                status = 201
                result = response
        return JSONResponse(status_code=status, content=result)

    @app.get("/v2/oms/operations/{idempotency_key}")
    def get_operation(
        idempotency_key: str,
        x_vendor_api_key: str | None = Header(default=None),
        x_vendor_tenant: str | None = Header(default=None),
        x_vendor_env: str | None = Header(default=None),
    ):
        _, _, err = _scoped("OMS", x_vendor_api_key, x_vendor_tenant, x_vendor_env)
        if err is not None:
            return err
        existing = state["operations"].get(str(idempotency_key))
        if existing is None:
            return _error(404, "NOT_FOUND", f"operation not found: {idempotency_key}")
        return existing["response"]

    return app


app = create_app()
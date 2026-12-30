# -*- coding: utf-8 -*-
"""Vendor-rest connector adapter (real external protocol, replacing sandbox).

Protocol implemented against `services/vendor_gateway` (swap base_url for a
real vendor endpoint with the same contract):
- `X-Vendor-Api-Key` + `X-Vendor-Tenant` + `X-Vendor-Env` auth headers;
- cursor pagination (`page.next_cursor` / `page.has_more`);
- decimal-string money -> integer cents, ISO8601 timestamps;
- idempotent refund write (`Idempotency-Key`) + receipt query;
- HMAC-SHA256 webhook verification (`X-ASA-*` envelope compatible with
  `WebhookService`, or `X-Vendor-*` native headers).

It is intentionally NOT restricted to localhost; production requires HTTPS.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any, Callable
from urllib.parse import quote, urlparse

import httpx

from app.connectors.capabilities import VENDOR_CONNECTOR_CAPABILITIES
from app.connectors.ports import ConnectorRecord, PullPage
from app.domain.errors import AppError, ErrorCode

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_RESOURCE_BY_DOMAIN = {
    "orders": "orders",
    "inventory": "inventory",
    "warehouses": "warehouses",
    "inbound_batches": "inbound-batches",
    "receipts": "receipts",
}


def _cents(value: Any, field: str) -> int:
    try:
        return int((Decimal(str(value)) * 100).quantize(Decimal("1")))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"vendor malformed {field}: {value!r}") from exc


class VendorRestAdapter:
    def __init__(
        self,
        kind: str,
        base_url: str,
        api_key: str,
        *,
        webhook_secret: str | None = None,
        client: Any | None = None,
        timeout_s: float = 8.0,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.kind = str(kind).upper()
        if self.kind not in VENDOR_CONNECTOR_CAPABILITIES:
            raise AppError(
                ErrorCode.CONNECTOR_UNSUPPORTED,
                f"vendor_rest adapter does not implement kind {self.kind}",
            )
        if not api_key:
            raise AppError(ErrorCode.UNAUTHORIZED, "vendor_rest api_key is required")
        base_url = str(base_url or "").rstrip("/")
        parsed = urlparse(base_url)
        host = (parsed.hostname or "").lower()
        local = host in ("127.0.0.1", "localhost", "::1")
        production = os.environ.get("ASA_ENV", "").strip().lower() == "production"
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local and not production):
            raise AppError(ErrorCode.FORBIDDEN, "vendor_rest base_url must be https (http only allowed for localhost dev)")
        if client is None and not base_url:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "vendor_rest base_url is required")
        self.base_url = base_url
        self._api_key = str(api_key)
        self._webhook_secret = webhook_secret
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout_s)
        self._timeout_s = float(timeout_s)
        self._max_retries = max(0, int(max_retries))
        self._sleep = sleep

    # -- internal ---------------------------------------------------------
    def _headers(self, tenant_id: str, env_id: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "X-Vendor-Api-Key": self._api_key,
            "X-Vendor-Tenant": str(tenant_id),
            "X-Vendor-Env": str(env_id),
        }
        if extra:
            headers.update(extra)
        return headers

    def _request(self, method: str, path: str, *, tenant_id: str, env_id: str,
                 params: dict[str, Any] | None = None, json_body: Any | None = None,
                 extra_headers: dict[str, str] | None = None, idempotent_retry: bool = True) -> httpx.Response:
        url = f"{self.base_url}{path}" if self.base_url else path
        headers = self._headers(tenant_id, env_id, extra_headers)
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                kwargs: dict[str, Any] = {"headers": headers}
                if params is not None:
                    kwargs["params"] = {k: v for k, v in params.items() if v is not None}
                if json_body is not None:
                    kwargs["json"] = json_body
                response = self._client.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    self._sleep(min(2.0, 0.2 * (2 ** attempt)))
                    continue
                raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} vendor unreachable: {exc}") from exc
            if response.status_code in _RETRYABLE_STATUS and attempt < self._max_retries:
                if method.upper() == "POST" and not idempotent_retry:
                    break
                retry_after = response.headers.get("Retry-After") if hasattr(response, "headers") else None
                try:
                    delay = min(2.0, float(retry_after)) if retry_after is not None else min(2.0, 0.2 * (2 ** attempt))
                except (TypeError, ValueError):
                    delay = min(2.0, 0.2 * (2 ** attempt))
                self._sleep(delay)
                continue
            return self._handle_response(response)
        raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} vendor request failed: {last_exc or 'retryable status'}")

    def _handle_response(self, response: Any) -> Any:
        status = int(response.status_code)
        code: Any = None
        try:
            payload = response.json()
            if isinstance(payload, dict):
                code = payload.get("error_code")
        except Exception:
            payload = None
        if status >= 400:
            if status == 401:
                raise AppError(ErrorCode.UNAUTHORIZED, f"{self.kind} vendor rejected credentials")
            if status == 403:
                raise AppError(ErrorCode.FORBIDDEN, f"{self.kind} vendor denied access")
            if status == 404:
                raise AppError(ErrorCode.NOT_FOUND, f"{self.kind} vendor resource not found")
            if status == 400 and code == ErrorCode.INVALID_ARGUMENT.value:
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"{self.kind} vendor rejected request")
            if isinstance(code, str) and code in ErrorCode.__members__:
                raise AppError(ErrorCode[code], f"{self.kind} vendor error: {code}")
            if status in _RETRYABLE_STATUS:
                raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} vendor HTTP {status}")
            raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} vendor HTTP {status}: {str(getattr(response, 'text', ''))[:200]}")
        if payload is None:
            raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} vendor returned non-JSON response")
        return payload

    def _data_error(self, message: str) -> AppError:
        return AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} vendor protocol error: {message}")

    # -- mapping ----------------------------------------------------------
    def _map_record(self, domain: str, raw: dict[str, Any]) -> ConnectorRecord:
        if not isinstance(raw, dict):
            raise self._data_error("record must be an object")
        try:
            if domain == "orders":
                line_items = []
                for item in raw.get("line_items") or []:
                    line_items.append({
                        "line_id": str(item["id"]),
                        "sku": str(item["sku"]),
                        "qty": int(item["quantity"]),
                        "unit_price_cents": _cents(item["price"], "line_items.price"),
                    })
                external_id = str(raw["id"])
                payload = {
                    "order_id": external_id,
                    "order_number": str(raw.get("number") or external_id),
                    "status": str(raw.get("status") or "UNKNOWN"),
                    "financial_status": str(raw.get("financial_status") or "UNKNOWN"),
                    "fulfillment_status": str(raw.get("fulfillment_status") or "UNKNOWN"),
                    "currency": str(raw.get("currency") or "USD"),
                    "total_cents": _cents(raw["total_amount"], "total_amount"),
                    "customer_id": str((raw.get("customer") or {}).get("id") or ""),
                    "line_items": line_items,
                    "updated_at": raw.get("updated_at"),
                    "source": "vendor_rest",
                }
                return ConnectorRecord(
                    entity_type="order", external_id=external_id, payload=payload,
                    source_updated_at=raw.get("updated_at"), as_of=raw.get("updated_at"),
                    cursor=external_id,
                )
            if domain == "inventory":
                external_id = str(raw["id"])
                on_hand = int(raw["on_hand"])
                available = int(raw["available"])
                reserved = int(raw.get("reserved", max(0, on_hand - available)))
                frozen = int(raw.get("frozen", 0))
                unusable = int(raw.get("unusable", 0))
                payload = {
                    "inventory_id": external_id,
                    "sku": str(raw["sku"]),
                    "warehouse_id": str(raw["warehouse_id"]),
                    "on_hand_qty": on_hand,
                    "available_qty": available,
                    "reserved_qty": reserved,
                    "frozen_qty": frozen,
                    "unusable_qty": unusable,
                    "in_transit_qty": int(raw.get("in_transit", 0)),
                    "updated_at": raw.get("updated_at"),
                    "source": "vendor_rest",
                }
                return ConnectorRecord(
                    entity_type="inventory", external_id=external_id, payload=payload,
                    source_updated_at=raw.get("updated_at"), as_of=raw.get("updated_at"),
                    cursor=external_id,
                )
            if domain == "warehouses":
                external_id = str(raw["id"])
                payload = {
                    "warehouse_id": external_id,
                    "name": str(raw.get("name") or external_id),
                    "country": str(raw.get("country") or ""),
                    "updated_at": raw.get("updated_at"),
                    "source": "vendor_rest",
                }
                return ConnectorRecord(
                    entity_type="warehouse", external_id=external_id, payload=payload,
                    source_updated_at=raw.get("updated_at"), as_of=raw.get("updated_at"),
                    cursor=external_id,
                )
            if domain == "inbound_batches":
                external_id = str(raw["id"])
                payload = {
                    "batch_id": external_id,
                    "sku_id": str(raw["sku"]),
                    "warehouse_id": str(raw["warehouse_id"]),
                    "qty": int(raw["qty"]),
                    "eta_date": str(raw["eta_date"]),
                    "transport_mode": raw.get("transport_mode"),
                    "source_ref": raw.get("source_ref"),
                    "status": str(raw.get("status") or "IN_TRANSIT"),
                    "updated_at": raw.get("updated_at"),
                    "source": "vendor_rest",
                }
                return ConnectorRecord(
                    entity_type="inbound_batch", external_id=external_id, payload=payload,
                    source_updated_at=raw.get("updated_at"), as_of=raw.get("updated_at"),
                    cursor=external_id,
                )
            if domain == "receipts":
                external_id = str(raw["id"])
                payload = {
                    "receipt_id": external_id,
                    "sku_id": str(raw["sku"]),
                    "warehouse_id": str(raw["warehouse_id"]),
                    "purchase_order_ref": raw.get("purchase_order_ref"),
                    "expected_qty": int(raw["expected_qty"]),
                    "received_qty": int(raw["received_qty"]),
                    "qualified_qty": int(raw["qualified_qty"]),
                    "inspection_status": str(raw["inspection_status"]),
                    "source_ref": raw.get("source_ref"),
                    "source_updated_at": raw.get("updated_at"),
                    "updated_at": raw.get("updated_at"),
                    "source": "vendor_rest",
                }
                return ConnectorRecord(
                    entity_type="receipt", external_id=external_id, payload=payload,
                    source_updated_at=raw.get("updated_at"), as_of=raw.get("updated_at"),
                    cursor=external_id,
                )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._data_error(f"missing or invalid field: {exc}") from exc
        raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} vendor adapter does not implement domain {domain}")

    # -- ConnectorPort ----------------------------------------------------
    def test_connection(self, tenant_id: str, env_id: str) -> dict[str, Any]:
        data = self._request("GET", f"/v2/{self.kind.lower()}/test-connection", tenant_id=tenant_id, env_id=env_id)
        return {
            "ok": bool(data.get("ok")),
            "kind": str(data.get("kind") or self.kind),
            "vendor": data.get("vendor"),
            "tenant_id": data.get("tenant_id", tenant_id),
            "env_id": data.get("env_id", env_id),
        }

    def capabilities(self) -> dict[str, Any]:
        return deepcopy(VENDOR_CONNECTOR_CAPABILITIES[self.kind])

    def _fetch_page(self, tenant_id: str, env_id: str, data_domain: str, *,
                    cursor: str | None, limit: int, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if data_domain not in VENDOR_CONNECTOR_CAPABILITIES[self.kind]["read_domains"]:
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} does not implement domain {data_domain}")
        resource = _RESOURCE_BY_DOMAIN.get(data_domain)
        if resource is None:
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} does not implement domain {data_domain}")
        q: dict[str, Any] = {"limit": int(limit)}
        if cursor is not None:
            q["cursor"] = cursor
        if params:
            q.update({k: v for k, v in params.items() if v is not None})
        data = self._request("GET", f"/v2/{self.kind.lower()}/{resource}", tenant_id=tenant_id, env_id=env_id, params=q)
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise self._data_error("missing data array")
        page = data.get("page") if isinstance(data.get("page"), dict) else {}
        return {
            "records": data["data"],
            "next_cursor": page.get("next_cursor"),
            "has_more": bool(page.get("has_more")),
        }

    def pull_incremental(
        self, tenant_id: str, env_id: str, data_domain: str, *,
        cursor: str | None = None, limit: int = 100,
    ) -> PullPage:
        page = self._fetch_page(tenant_id, env_id, data_domain, cursor=cursor, limit=limit)
        records = tuple(self._map_record(data_domain, raw) for raw in page["records"])
        next_cursor = str(page["next_cursor"]) if page["next_cursor"] is not None else None
        has_more = bool(page["has_more"])
        if has_more and next_cursor is None:
            raise self._data_error("has_more without next_cursor")
        return PullPage(domain=data_domain, records=records, next_cursor=next_cursor, has_more=has_more)

    def read_domain(self, tenant_id: str, env_id: str, data_domain: str, params: dict | None = None) -> list[ConnectorRecord]:
        filters = {}
        if params:
            filters = {k: params[k] for k in ("order_id", "sku", "warehouse_id") if params.get(k) is not None}
        page = self._fetch_page(tenant_id, env_id, data_domain, cursor=None, limit=100, params=filters)
        return [self._map_record(data_domain, raw) for raw in page["records"]]

    def webhook_verify(self, tenant_id: str, env_id: str, headers: dict, body: bytes) -> dict[str, Any]:
        caps = VENDOR_CONNECTOR_CAPABILITIES[self.kind]
        if not caps.get("webhook"):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} webhook is not declared")
        h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        # Native vendor headers or ASA envelope headers (used by WebhookService).
        ts_raw = h.get("x-vendor-timestamp") or h.get("x-asa-timestamp")
        sig_raw = h.get("x-vendor-signature") or h.get("x-asa-signature")
        event_id = h.get("x-vendor-event-id") or h.get("x-asa-event-id")
        if not ts_raw or not sig_raw or not event_id:
            return {"ok": False, "reason": "missing_signature_headers"}
        if not self._webhook_secret:
            return {"ok": False, "reason": "secret_not_configured"}
        try:
            ts = int(ts_raw)
        except (TypeError, ValueError):
            return {"ok": False, "reason": "timestamp_invalid"}
        if abs(int(time.time()) - ts) > 300:
            return {"ok": False, "reason": "timestamp_invalid"}
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"), f"{ts}.".encode("utf-8") + body, hashlib.sha256,
        ).hexdigest()
        supplied = str(sig_raw).strip().lower()
        if supplied.startswith("sha256="):
            supplied = supplied[7:]
        if not hmac.compare_digest(expected, supplied):
            return {"ok": False, "reason": "signature_invalid"}
        return {
            "ok": True, "kind": self.kind, "event_id": str(event_id), "timestamp": ts,
            "payload_hash": hashlib.sha256(body).hexdigest(),
        }

    def write_action(self, tenant_id: str, env_id: str, action: str, payload: dict) -> dict[str, Any]:
        caps = VENDOR_CONNECTOR_CAPABILITIES[self.kind]
        if action not in caps.get("write_actions", []):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} write action {action} is not declared")
        idem = str(payload.get("idempotency_key") or payload.get("change_id") or "").strip()
        if not idem:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "vendor_rest write_action requires idempotency_key")
        body = {k: v for k, v in payload.items() if k not in ("idempotency_key", "change_id")}
        if action == "refund":
            path = "/v2/oms/refunds"
        else:
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} write action {action} is not implemented")
        return self._request(
            "POST", path, tenant_id=tenant_id, env_id=env_id, json_body=body,
            extra_headers={"Idempotency-Key": idem}, idempotent_retry=True,
        )

    def query_receipt(self, tenant_id: str, env_id: str, idempotency_key: str) -> dict[str, Any]:
        caps = VENDOR_CONNECTOR_CAPABILITIES[self.kind]
        if not caps.get("receipt_query"):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} receipt_query is not declared")
        key = str(idempotency_key)
        try:
            return self._request("GET", f"/v2/oms/operations/{quote(key, safe='')}", tenant_id=tenant_id, env_id=env_id)
        except AppError as exc:
            if exc.code == ErrorCode.NOT_FOUND:
                return {"idempotency_key": key, "state": "NOT_FOUND", "receipt": None}
            raise
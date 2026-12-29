# -*- coding: utf-8 -*-
"""HTTP adapter for the local sandbox (:8050) implementing ConnectorPort."""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

import httpx

from app.connectors.capabilities import capabilities_for
from app.connectors.ports import ConnectorRecord, PullPage
from app.domain.errors import AppError, ErrorCode


class HttpConnectorAdapter:
    def __init__(self, kind: str, base_url: str | None = None, client: Any | None = None) -> None:
        self.kind = str(kind)
        capabilities_for(self.kind)  # validates kind
        if os.environ.get("ASA_ENV", "").strip().lower() == "production":
            raise AppError(ErrorCode.FORBIDDEN, "sandbox connectors are forbidden in production")
        if base_url is None:
            base_url = os.environ.get("ASA_SANDBOX_BASE_URL", "http://127.0.0.1:8050")
        base_url = str(base_url).rstrip("/")
        if base_url:
            parsed = urlparse(base_url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme not in ("http", "https") or host not in ("127.0.0.1", "localhost", "::1"):
                raise AppError(ErrorCode.FORBIDDEN, "sandbox base_url must be localhost")
        elif client is None:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "sandbox base_url is required")
        self.base_url = base_url
        self._client = client or httpx.Client(base_url=self.base_url, timeout=5.0)

    # -- internal ---------------------------------------------------------
    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if os.environ.get("ASA_ENV", "").strip().lower() == "production":
            raise AppError(ErrorCode.FORBIDDEN, "sandbox connectors are forbidden in production")
        url = f"{self.base_url}{path}" if self.base_url else path
        try:
            response = self._client.request(method, url, **kwargs) if hasattr(self._client, "request") else getattr(self._client, method.lower())(url, **kwargs)
        except httpx.HTTPError as exc:
            raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} sandbox unreachable: {exc}") from exc
        if response.status_code >= 400:
            code = None
            try:
                code = response.json().get("error_code")
            except Exception:
                code = None
            if response.status_code == 501 or code == ErrorCode.CONNECTOR_UNSUPPORTED.value:
                raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} capability is not supported")
            if response.status_code == 404 and code == ErrorCode.CONNECTOR_NOT_FOUND.value:
                raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"{self.kind} not found")
            if response.status_code == 404:
                raise AppError(ErrorCode.NOT_FOUND, "sandbox resource not found")
            if response.status_code == 403:
                raise AppError(ErrorCode.FORBIDDEN, f"{self.kind} sandbox permission revoked")
            if response.status_code == 400 and code == ErrorCode.INVALID_ARGUMENT.value:
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"{self.kind} rejected request")
            if isinstance(code, str) and code in ErrorCode.__members__:
                raise AppError(ErrorCode[code], f"{self.kind} sandbox rejected request: {code}")
            raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"{self.kind} sandbox HTTP {response.status_code}: {response.text[:200]}")
        return response

    @staticmethod
    def _record(raw: dict[str, Any], domain_record: bool = True) -> ConnectorRecord:
        return ConnectorRecord(
            entity_type=str(raw["entity_type"]),
            external_id=str(raw["external_id"]),
            payload=dict(raw["payload"]),
            source_updated_at=raw.get("source_updated_at"),
            as_of=raw.get("as_of"),
            cursor=str(raw["cursor"]) if raw.get("cursor") is not None else None,
        )

    def _prefix(self) -> str:
        return f"/v1/{self.kind.lower()}"

    # -- ConnectorPort ----------------------------------------------------
    def test_connection(self, tenant_id: str, env_id: str) -> dict[str, Any]:
        resp = self._request("GET", f"{self._prefix()}/test-connection", params={"tenant_id": tenant_id, "env_id": env_id})
        return resp.json()

    def capabilities(self) -> dict[str, Any]:
        resp = self._request("GET", f"{self._prefix()}/capabilities")
        return resp.json()

    def pull_incremental(
        self,
        tenant_id: str,
        env_id: str,
        data_domain: str,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> PullPage:
        caps = capabilities_for(self.kind)
        if data_domain not in caps.get("read_domains", []):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} does not implement domain {data_domain}")
        params: dict[str, Any] = {"tenant_id": tenant_id, "env_id": env_id, "limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        resp = self._request("GET", f"{self._prefix()}/domains/{data_domain}/records", params=params)
        data = resp.json()
        records = tuple(self._record(r) for r in data["records"])
        return PullPage(
            domain=data["domain"],
            records=records,
            next_cursor=data.get("next_cursor"),
            has_more=bool(data.get("has_more")),
        )

    def read_domain(self, tenant_id: str, env_id: str, data_domain: str, params: dict | None = None) -> list[ConnectorRecord]:
        caps = capabilities_for(self.kind)
        if data_domain not in caps.get("read_domains", []):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} does not implement domain {data_domain}")
        q = {"tenant_id": tenant_id, "env_id": env_id}
        if params:
            q.update({k: v for k, v in params.items() if v is not None})
        resp = self._request("GET", f"{self._prefix()}/domains/{data_domain}/read", params=q)
        return [self._record(r) for r in resp.json()["records"]]

    def webhook_verify(self, tenant_id: str, env_id: str, headers: dict, body: bytes) -> dict[str, Any]:
        caps = capabilities_for(self.kind)
        if not caps.get("webhook"):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} webhook is not declared")
        resp = self._request(
            "POST", f"{self._prefix()}/webhook/verify",
            params={"tenant_id": tenant_id, "env_id": env_id},
            headers={str(k).lower(): str(v) for k, v in (headers or {}).items()},
            content=body,
        )
        return resp.json()

    def write_action(self, tenant_id: str, env_id: str, action: str, payload: dict) -> dict[str, Any]:
        caps = capabilities_for(self.kind)
        if action not in caps.get("write_actions", []):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} write action {action} is not declared")
        raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} write_action is not implemented")

    def query_receipt(self, tenant_id: str, env_id: str, idempotency_key: str) -> dict[str, Any]:
        caps = capabilities_for(self.kind)
        if not caps.get("receipt_query"):
            raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} receipt_query is not declared")
        raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"{self.kind} receipt_query is not implemented")
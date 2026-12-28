# -*- coding: utf-8 -*-
"""Unified connector adapter port (docs/03 §3.1).

Every connector family (ERP/OMS/WMS/CRM/FINANCE/CHANNEL) implements or
explicitly rejects through the same methods; business services never talk to
raw vendor payloads directly.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ConnectorRecord:
    entity_type: str
    external_id: str
    payload: dict[str, Any]
    source_updated_at: str | None
    as_of: str | None
    cursor: str | None = None


@dataclass(frozen=True)
class PullPage:
    domain: str
    records: tuple[ConnectorRecord, ...]
    next_cursor: str | None
    has_more: bool


@runtime_checkable
class ConnectorPort(Protocol):
    kind: str

    def test_connection(self, tenant_id: str, env_id: str) -> dict[str, Any]: ...

    def capabilities(self) -> dict[str, Any]: ...

    def pull_incremental(
        self,
        tenant_id: str,
        env_id: str,
        data_domain: str,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> PullPage: ...

    def webhook_verify(self, tenant_id: str, env_id: str, headers: dict, body: bytes) -> dict[str, Any]: ...

    def read_domain(self, tenant_id: str, env_id: str, data_domain: str, params: dict | None = None) -> list[ConnectorRecord]: ...

    def write_action(self, tenant_id: str, env_id: str, action: str, payload: dict) -> dict[str, Any]: ...

    def query_receipt(self, tenant_id: str, env_id: str, idempotency_key: str) -> dict[str, Any]: ...
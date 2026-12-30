# -*- coding: utf-8 -*-
"""Connector-backed write/receipt seam for real external platforms.

This is the execution boundary for connectors declaring `write_actions` +
`receipt_query` (e.g. vendor_rest OMS refund). It enforces connector status and
capability gates before calling the adapter and never stores secrets.
"""
from __future__ import annotations

from typing import Any

from app.connectors.factory import adapter_for_connector
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode


class ConnectorWriteService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database
        self.connectors = ConnectorService(database)

    def _adapter(self, connector_id: str, capability: str, value: Any = None, *, client: Any | None = None):
        self.connectors.assert_capability(connector_id, capability, value)
        connector = self.connectors.get(connector_id)
        if connector is None:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector not found: {connector_id}")
        return connector, adapter_for_connector(connector, client=client)

    def execute(self, connector_id: str, action: str, payload: dict[str, Any], *, client: Any | None = None) -> dict[str, Any]:
        connector, adapter = self._adapter(connector_id, "write_actions", action, client=client)
        body = dict(payload)
        idem = str(body.get("idempotency_key") or body.get("change_id") or "").strip()
        if not idem:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "connector write requires idempotency_key or change_id")
        body.setdefault("idempotency_key", idem)
        result = adapter.write_action(connector["tenant_id"], connector["env_id"], action, body)
        return {
            **result,
            "connector_id": connector_id,
            "idempotency_key": idem,
            "action": action,
        }

    def query_receipt(self, connector_id: str, idempotency_key: str, *, client: Any | None = None) -> dict[str, Any]:
        connector, adapter = self._adapter(connector_id, "receipt_query", True, client=client)
        result = adapter.query_receipt(connector["tenant_id"], connector["env_id"], idempotency_key)
        return {**result, "connector_id": connector_id}
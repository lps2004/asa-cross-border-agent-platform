# -*- coding: utf-8 -*-
"""Connector registry: six kinds always registered; M1 implements four via sandbox."""
from __future__ import annotations

from typing import Any

from app.connectors.capabilities import SEEDED_KINDS, capabilities_for
from app.connectors.http_adapter import HttpConnectorAdapter
from app.connectors.ports import ConnectorPort
from app.domain.errors import AppError, ErrorCode


class ConnectorRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, ConnectorPort] = {}

    def register(self, adapter: ConnectorPort) -> None:
        kind = str(adapter.kind)
        try:
            capabilities_for(kind)
        except KeyError as exc:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"unknown connector kind: {kind}") from exc
        if kind in self._adapters:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"connector kind already registered: {kind}")
        self._adapters[kind] = adapter

    def get(self, kind: str) -> ConnectorPort:
        try:
            return self._adapters[str(kind)]
        except KeyError as exc:
            raise AppError(ErrorCode.CONNECTOR_NOT_FOUND, f"connector kind not registered: {kind}") from exc

    def kinds(self) -> tuple[str, ...]:
        return tuple(self._adapters)

    def capabilities(self) -> dict[str, dict]:
        return {kind: capabilities_for(kind) for kind in self._adapters}

    @classmethod
    def build_default(cls, base_url: str = "http://127.0.0.1:8050", client: Any | None = None) -> "ConnectorRegistry":
        registry = cls()
        for kind in SEEDED_KINDS:
            registry.register(HttpConnectorAdapter(kind, base_url=base_url, client=client))
        return registry
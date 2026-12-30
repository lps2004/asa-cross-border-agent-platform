# -*- coding: utf-8 -*-
"""Resolve a registered connector row into the matching adapter implementation.

Default (`adapter_type` absent or `sandbox_http`) keeps the M5 local sandbox.
`adapter_type="vendor_rest"` builds the external real-protocol adapter and
resolves `secret_ref` / `webhook_secret_ref` from environment references only.
"""
from __future__ import annotations

import json
import os
from typing import Any, Mapping

from app.connectors.http_adapter import HttpConnectorAdapter
from app.connectors.ports import ConnectorPort
from app.connectors.vendors.vendor_rest import VendorRestAdapter
from app.domain.errors import AppError, ErrorCode

_SANDBOX_TYPES = {"", "sandbox", "sandbox_http", "http"}


def resolve_secret_ref(secret_ref: str | None, *, environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    ref = str(secret_ref or "").strip()
    if not ref.startswith("env:") or len(ref) <= 4:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "secret_ref must use env:NAME (plaintext secrets are forbidden)")
    name = ref[4:]
    value = env.get(name)
    if not value:
        raise AppError(ErrorCode.CONNECTOR_UNAVAILABLE, f"secret environment variable not configured: {name}")
    return value


def _caps_of(connector: dict[str, Any]) -> dict[str, Any]:
    caps = connector.get("capabilities_json") or {}
    if isinstance(caps, str):
        try:
            caps = json.loads(caps)
        except json.JSONDecodeError as exc:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "connector capabilities_json is invalid JSON") from exc
    if not isinstance(caps, dict):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "connector capabilities_json must be an object")
    return caps


def adapter_for_connector(
    connector: dict[str, Any],
    *,
    client: Any | None = None,
    environ: Mapping[str, str] | None = None,
) -> ConnectorPort:
    kind = str(connector.get("kind") or "").upper()
    caps = _caps_of(connector)
    adapter_type = str(caps.get("adapter_type") or "").strip().lower()
    base_url = str(connector.get("base_url") or "")
    if adapter_type in _SANDBOX_TYPES:
        return HttpConnectorAdapter(kind, base_url=base_url, client=client)
    if adapter_type == "vendor_rest":
        api_key = resolve_secret_ref(connector.get("secret_ref"), environ=environ)
        webhook_secret: str | None = None
        webhook_ref = caps.get("webhook_secret_ref")
        if webhook_ref:
            try:
                webhook_secret = resolve_secret_ref(str(webhook_ref), environ=environ)
            except AppError as exc:
                # Webhook secret is optional for read/write-only usage; webhook_verify
                # fails closed with secret_not_configured when it is absent.
                if exc.code != ErrorCode.CONNECTOR_UNAVAILABLE:
                    raise
        return VendorRestAdapter(
            kind=kind, base_url=base_url, api_key=api_key,
            webhook_secret=webhook_secret, client=client,
        )
    raise AppError(ErrorCode.CONNECTOR_UNSUPPORTED, f"unsupported connector adapter_type: {adapter_type}")
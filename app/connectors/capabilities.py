# -*- coding: utf-8 -*-
"""Connector capability matrix and entity/domain mapping (docs/03 §3.1, M5)."""
from __future__ import annotations

from copy import deepcopy

from app.domain.enums import ConnectorKind


def _caps(kind: str, read_domains: list[str], *, webhook: bool = False) -> dict:
    return {
        "kind": kind,
        "implemented": True,
        "read_domains": read_domains,
        "write_actions": [],
        "receipt_query": False,
        "webhook": webhook,
        "import": True,
        "auth_scope": ["tenant", "env"],
    }


# M5: all six connector families are readable in the local sandbox. Write/receipt
# capabilities are deliberately not claimed until a real adapter exists.
CONNECTOR_CAPABILITIES: dict[str, dict] = {
    ConnectorKind.ERP.value: _caps("ERP", ["catalog"]),
    ConnectorKind.OMS.value: _caps("OMS", ["orders"], webhook=True),
    ConnectorKind.WMS.value: _caps("WMS", ["inventory", "warehouses", "inbound_batches", "receipts"]),
    ConnectorKind.CRM.value: _caps("CRM", ["customers"]),
    ConnectorKind.FINANCE.value: _caps("FINANCE", ["finance"]),
    ConnectorKind.CHANNEL.value: _caps("CHANNEL", ["shops"], webhook=True),
}


def _vendor_caps(kind: str, read_domains: list[str], *, write_actions: list[str] | None = None,
                 receipt_query: bool = False, webhook: bool = False) -> dict:
    caps = _caps(kind, read_domains, webhook=webhook)
    caps.update({
        "adapter_type": "vendor_rest",
        "vendor": "vendor-reference-gateway",
        "write_actions": list(write_actions or []),
        "receipt_query": bool(receipt_query),
    })
    return caps


# Real-protocol adapter (vendor-rest) slice: OMS orders + refund write/receipt,
# WMS inventory/warehouses read. Register a connector with these capabilities
# to route ingestion/write calls through VendorRestAdapter instead of sandbox.
VENDOR_CONNECTOR_CAPABILITIES: dict[str, dict] = {
    ConnectorKind.OMS.value: _vendor_caps(
        "OMS", ["orders"], write_actions=["refund"], receipt_query=True, webhook=True,
    ),
    ConnectorKind.WMS.value: _vendor_caps(
        "WMS", ["inventory", "warehouses", "inbound_batches", "receipts"],
    ),
}

DATA_DOMAIN_ENTITY: dict[str, str] = {
    "catalog": "product",
    "inventory": "inventory",
    "orders": "order",
    "customers": "customer",
    "warehouses": "warehouse",
    "inbound_batches": "inbound_batch",
    "receipts": "receipt",
    "shops": "shop",
    "finance": "finance_fee",
}
ENTITY_DATA_DOMAIN: dict[str, str] = {v: k for k, v in DATA_DOMAIN_ENTITY.items()}
SEEDED_KINDS: tuple[str, ...] = tuple(CONNECTOR_CAPABILITIES)
READ_DOMAIN_TO_KIND: dict[str, str] = {
    domain: kind
    for kind, caps in CONNECTOR_CAPABILITIES.items()
    for domain in caps["read_domains"]
}


def capabilities_for(kind: str) -> dict:
    try:
        return deepcopy(CONNECTOR_CAPABILITIES[str(kind)])
    except KeyError as exc:
        raise KeyError(f"unknown connector kind: {kind}") from exc
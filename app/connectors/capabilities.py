# -*- coding: utf-8 -*-
"""Connector capability matrix and entity/domain mapping (docs/03 §3.1)."""
from __future__ import annotations

from copy import deepcopy

from app.domain.enums import ConnectorKind

# M1: ERP/OMS/WMS/CRM implemented in the sandbox; FINANCE/CHANNEL are explicit placeholders.
CONNECTOR_CAPABILITIES: dict[str, dict] = {
    ConnectorKind.ERP.value: {
        "kind": "ERP", "implemented": True, "read_domains": ["catalog"],
        "write_actions": [], "receipt_query": False, "webhook": False,
    },
    ConnectorKind.OMS.value: {
        "kind": "OMS", "implemented": True, "read_domains": ["orders"],
        "write_actions": [], "receipt_query": False, "webhook": False,
    },
    ConnectorKind.WMS.value: {
        "kind": "WMS", "implemented": True, "read_domains": ["inventory"],
        "write_actions": [], "receipt_query": False, "webhook": False,
    },
    ConnectorKind.CRM.value: {
        "kind": "CRM", "implemented": True, "read_domains": ["customers"],
        "write_actions": [], "receipt_query": False, "webhook": False,
    },
    ConnectorKind.FINANCE.value: {
        "kind": "FINANCE", "implemented": False, "read_domains": [],
        "write_actions": [], "receipt_query": False, "webhook": False,
    },
    ConnectorKind.CHANNEL.value: {
        "kind": "CHANNEL", "implemented": False, "read_domains": [],
        "write_actions": [], "receipt_query": False, "webhook": False,
    },
}

DATA_DOMAIN_ENTITY: dict[str, str] = {
    "catalog": "product",
    "inventory": "inventory",
    "orders": "order",
    "customers": "customer",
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
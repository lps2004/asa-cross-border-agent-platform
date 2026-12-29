# -*- coding: utf-8 -*-
"""Whitelisted snapshot-graph schema. Only these labels/relationships may be written or queried."""
from __future__ import annotations

from app.domain.errors import AppError, ErrorCode

ALLOWED_LABELS: dict[str, str] = {
    "Tenant": "entity_id",
    "Environment": "entity_id",
    "Warehouse": "warehouse_id",
    "Supplier": "supplier_id",
    "SKU": "sku_id",
    "PurchaseOrder": "po_no",
    "SalesOrder": "order_no",
}

# relationship -> (start_label, end_label)
ALLOWED_RELATIONSHIPS: dict[str, tuple[str, str]] = {
    "HAS_ENV": ("Tenant", "Environment"),
    "STORES": ("Warehouse", "SKU"),
    "SUPPLIED_BY": ("SKU", "Supplier"),
    "PLACED_WITH": ("PurchaseOrder", "Supplier"),
    "CONTAINS_PO": ("PurchaseOrder", "SKU"),
    "CONTAINS_ORDER": ("SalesOrder", "SKU"),
}

SCOPE_FIELDS = ("tenant_id", "env_id", "snapshot_id")
PROVENANCE_FIELDS = ("source_table", "source_pk", "source_version", "row_hash")


def assert_label(label: str) -> str:
    if label not in ALLOWED_LABELS:
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"graph label not whitelisted: {label}")
    return label


def assert_relationship(rel_type: str, start_label: str, end_label: str) -> str:
    if rel_type not in ALLOWED_RELATIONSHIPS:
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"graph relationship not whitelisted: {rel_type}")
    expected = ALLOWED_RELATIONSHIPS[rel_type]
    if (start_label, end_label) != expected:
        raise AppError(
            ErrorCode.INVALID_ARGUMENT,
            f"graph relationship endpoints invalid for {rel_type}: {start_label}->{end_label}",
        )
    return rel_type
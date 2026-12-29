# -*- coding: utf-8 -*-
"""Minimal M1 metric semantic layer definitions (deterministic Decimal math)."""
from __future__ import annotations

from datetime import datetime

from app.infrastructure.util import canonical_json

METRIC_VERSION = "v1"
SUPPLY_RULE_VERSION = "SP-2026-12-v1"
AFTERSALES_RULE_VERSION = "RP-2026-12-v1"
METRIC_LAYER_VERSION = METRIC_VERSION
# Snapshot source identities are derived from these versions; mutate only in tests.
RULE_VERSIONS: dict[str, str] = {
    "supply": SUPPLY_RULE_VERSION,
    "aftersales": AFTERSALES_RULE_VERSION,
    "metric_layer": METRIC_LAYER_VERSION,
}

METRIC_DEFINITIONS: tuple[dict, ...] = (
    {
        "metric_key": "sku_on_hand_qty",
        "version": METRIC_VERSION,
        "name": "SKU 在库数量",
        "formula_text": "on_hand_qty",
        "unit": "qty",
        "currency": None,
        "definition_json": {
            "window": "snapshot",
            "entity_type": "inventory",
            "dimension": "sku",
            "aggregation": "sum",
            "value_type": "decimal",
            "decimals": 6,
            "allowed_roles": ["ADMIN", "ANALYST", "BUYER", "AUDITOR"],
        },
    },
    {
        "metric_key": "sku_available_qty",
        "version": METRIC_VERSION,
        "name": "SKU 可用数量",
        "formula_text": "max(0, on_hand_qty - reserved_qty) + in_transit_qty",
        "unit": "qty",
        "currency": None,
        "definition_json": {
            "window": "snapshot",
            "entity_type": "inventory",
            "dimension": "sku",
            "aggregation": "sum",
            "value_type": "decimal",
            "decimals": 6,
            "allowed_roles": ["ADMIN", "ANALYST", "BUYER", "AUDITOR"],
        },
    },
    {
        "metric_key": "inventory_available_total",
        "version": METRIC_VERSION,
        "name": "库存可用总数",
        "formula_text": "sum(max(0, on_hand_qty - reserved_qty) + in_transit_qty)",
        "unit": "qty",
        "currency": None,
        "definition_json": {
            "window": "snapshot",
            "entity_type": "inventory",
            "dimension": "all",
            "aggregation": "sum",
            "value_type": "decimal",
            "decimals": 6,
            "allowed_roles": ["ADMIN", "ANALYST", "BUYER", "AUDITOR"],
        },
    },
)


def ensure_metric_definitions(cur, created_at: datetime) -> None:
    for definition in METRIC_DEFINITIONS:
        cur.execute(
            """
            INSERT INTO metric_definitions
              (metric_key, version, name, formula_text, unit, currency,
               definition_json, active, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s)
            ON DUPLICATE KEY UPDATE metric_key=metric_key
            """,
            (
                definition["metric_key"], definition["version"], definition["name"],
                definition["formula_text"], definition["unit"], definition["currency"],
                canonical_json(definition["definition_json"]), created_at,
            ),
        )
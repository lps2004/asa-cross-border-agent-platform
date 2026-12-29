# -*- coding: utf-8 -*-
"""Deterministic sandbox fixtures for all six connector families (two tenants/envs)."""
from __future__ import annotations

from copy import deepcopy

from app.fixtures import synthetic as F

AS_OF = "2026-12-28T12:00:00+08:00"
SCENARIOS: tuple[str, ...] = (
    "BASELINE", "STALE_WMS", "MISSING_FEE", "PERMISSION_REVOKED", "DUPLICATE_EVENT",
)
SCENARIO_HEADER = "X-ASA-Sandbox-Scenario"
ALLOWED_SCOPES: dict[str, tuple[str, ...]] = {
    "TNT-000001": ("ENV-000001", "ENV-000002"),
    "TNT-000002": ("ENV-000003", "ENV-000004"),
}
DOMAIN_SOURCE_UPDATED_AT: dict[str, str] = {
    "catalog": "2026-12-27T18:00:00+08:00",
    "inventory": "2026-12-28T10:00:00+08:00",
    "orders": "2026-12-27T20:00:00+08:00",
    "customers": "2026-12-27T16:00:00+08:00",
    "warehouses": "2026-12-28T09:00:00+08:00",
    "shops": "2026-12-28T09:30:00+08:00",
    "finance": "2026-12-28T08:00:00+08:00",
}


def scope_allowed(tenant_id: str, env_id: str) -> bool:
    return env_id in ALLOWED_SCOPES.get(tenant_id, ())


def _records_for(domain: str) -> list[dict]:
    ts = DOMAIN_SOURCE_UPDATED_AT[domain]
    raw_records: list[tuple[str, str, dict]] = []
    if domain == "catalog":
        for idx, sku in enumerate(F.SKU_IDS, start=1):
            raw_records.append((
                "product",
                f"ERP-{sku}",
                {
                    "sku_ref": sku,
                    "title": f"合成商品 {sku}",
                    "category": F.CATEGORIES[(idx - 1) % len(F.CATEGORIES)],
                    "warehouse_id": F.WAREHOUSES[(idx - 1) % len(F.WAREHOUSES)],
                    "supplier_id": F.SUPPLIERS[(idx - 1) % len(F.SUPPLIERS)],
                    "unit_cost_cents": F.SKU_UNIT_COST_CENTS[sku],
                    "currency": "USD",
                    "active": True,
                },
            ))
    elif domain == "inventory":
        for idx, sku in enumerate(F.SKU_IDS, start=1):
            on_hand, in_transit, reserved = F.SKU_INVENTORY[sku]
            raw_records.append((
                "inventory",
                f"WMS-{sku}",
                {
                    "warehouse_id": F.WAREHOUSES[(idx - 1) % len(F.WAREHOUSES)],
                    "on_hand_qty": on_hand,
                    "in_transit_qty": in_transit,
                    "reserved_qty": reserved,
                },
            ))
    elif domain == "orders":
        for order in F.ORDERS:
            raw_records.append((
                "order",
                order["order_no"],
                {
                    "customer_id": order["user_id"],
                    "status": order["status"],
                    "province_code": order["province_code"],
                    "city": order["city"],
                    "goods_cents": order["goods_cents"],
                    "discount_cents": order["discount_cents"],
                    "freight_cents": order["freight_cents"],
                    "paid_cents": order["paid_cents"],
                    "currency": "USD",
                    "items": [
                        {
                            "line_no": item["line_no"],
                            "sku_id": item["sku_id"],
                            "category": item["category"],
                            "qty": item["qty"],
                            "unit_price_cents": item["unit_price_cents"],
                            "discount_share_cents": item["discount_share_cents"],
                        }
                        for item in order["items"]
                    ],
                },
            ))
    elif domain == "customers":
        for idx, buyer in enumerate(F.BUYERS, start=1):
            raw_records.append((
                "customer",
                f"CRM-{buyer}",
                {
                    "display_name": f"合成买家 {idx}",
                    "email_masked": f"buyer{idx}@example.test",
                    "tier": "STANDARD",
                    "region_code": F.REGIONS[(idx - 1) % len(F.REGIONS)][0],
                },
            ))
    elif domain == "warehouses":
        for idx, wh in enumerate(F.WAREHOUSES, start=1):
            raw_records.append((
                "warehouse",
                f"WMS-WH-{idx}",
                {
                    "warehouse_id": wh,
                    "name": f"合成仓库 {idx}",
                    "region_code": F.REGIONS[(idx - 1) % len(F.REGIONS)][0],
                    "active": True,
                    "capacity_units": 10000 * idx,
                },
            ))
    elif domain == "shops":
        for idx, shop in enumerate(("SHOP-US-01", "SHOP-DE-01"), start=1):
            raw_records.append((
                "shop",
                f"CHN-{shop}",
                {
                    "shop_id": shop,
                    "shop_name": f"合成店铺 {idx}",
                    "channel": "MARKETPLACE",
                    "region_code": F.REGIONS[(idx - 1) % len(F.REGIONS)][0],
                    "active": True,
                },
            ))
    elif domain == "finance":
        for idx, order in enumerate(F.ORDERS[:4], start=1):
            raw_records.append((
                "finance_fee",
                f"FIN-{order['order_no']}",
                {
                    "fee_id": f"FIN-{idx:04d}",
                    "order_no": order["order_no"],
                    "fee_type": "COMMISSION",
                    "amount_cents": 100 * idx,
                    "currency": "USD",
                    "status": "POSTED",
                },
            ))
    else:
        raise KeyError(domain)

    records: list[dict] = []
    for cursor, (entity_type, external_id, payload) in enumerate(raw_records, start=1):
        records.append(
            {
                "entity_type": entity_type,
                "external_id": external_id,
                "payload": payload,
                "source_updated_at": ts,
                "as_of": AS_OF,
                "cursor": str(cursor),
            }
        )
    return records


_DOMAIN_FIXTURES: dict[str, list[dict]] = {
    domain: _records_for(domain) for domain in (
        "catalog", "inventory", "orders", "customers", "warehouses", "shops", "finance"
    )
}


def domain_records(domain: str, scenario: str = "BASELINE") -> list[dict]:
    scenario = (scenario or "BASELINE").upper()
    if scenario not in SCENARIOS:
        raise KeyError(scenario)
    records = deepcopy(_DOMAIN_FIXTURES[domain])
    if scenario == "STALE_WMS" and domain == "inventory":
        for record in records:
            record["source_updated_at"] = "2026-12-20T10:00:00+08:00"
    elif scenario == "MISSING_FEE" and domain == "finance":
        records = records[:2]
    elif scenario == "DUPLICATE_EVENT" and domain == "orders" and records:
        dup = deepcopy(records[0])
        dup["cursor"] = str(len(records) + 1)
        records.append(dup)
    return records
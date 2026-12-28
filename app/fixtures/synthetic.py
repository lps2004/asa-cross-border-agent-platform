# -*- coding: utf-8 -*-
"""Deterministic synthetic fixture specifications shared by seeds and evaluations."""
from __future__ import annotations

SEED = "20261228"
AS_OF = "2026-12-28T12:00:00+08:00"

WAREHOUSES = ("WH-US-01", "WH-DE-01")
SUPPLIERS = ("SUP-01", "SUP-02", "SUP-03", "SUP-04")
SKU_IDS = tuple(f"SKU-{n}" for n in range(1001, 1017))
SUPPLY_POLICY_ID = "SP-2026-12-v1"
SUPPLY_BUDGET_CENTS = 300000

# Deterministic supply seed specs (shared by seed_supply.py and sandbox fixtures).
SKU_UNIT_COST_CENTS: dict[str, int] = {
    "SKU-1001": 1200, "SKU-1002": 1300, "SKU-1003": 1400, "SKU-1004": 1500,
    "SKU-1005": 1100, "SKU-1006": 1200, "SKU-1007": 1300, "SKU-1008": 1400,
    "SKU-1009": 1500, "SKU-1010": 1600, "SKU-1011": 1700,
    "SKU-1012": 1800, "SKU-1013": 1900, "SKU-1014": 2000,
    "SKU-1015": 2100, "SKU-1016": 2200,
}
# sku_id -> (on_hand_qty, in_transit_qty, reserved_qty)
SKU_INVENTORY: dict[str, tuple[int, int, int]] = {
    "SKU-1001": (12, 0, 0), "SKU-1002": (12, 0, 0), "SKU-1003": (12, 0, 0), "SKU-1004": (12, 0, 0),
    "SKU-1005": (40, 0, 2), "SKU-1006": (40, 0, 2), "SKU-1007": (40, 0, 2), "SKU-1008": (40, 0, 2),
    "SKU-1009": (35, 0, 5), "SKU-1010": (35, 0, 5), "SKU-1011": (35, 0, 5),
    "SKU-1012": (50, 0, 0), "SKU-1013": (50, 0, 0), "SKU-1014": (50, 0, 0),
    "SKU-1015": (20, 0, 0), "SKU-1016": (20, 0, 0),
}

# Target distribution: 4 / 4 / 3 / 3 / 2 = 16 SKUs (docs/05 §2.6).
CLASSIFICATION_BY_SKU: dict[str, str] = {
    "SKU-1001": "STOCKOUT_RISK",
    "SKU-1002": "STOCKOUT_RISK",
    "SKU-1003": "STOCKOUT_RISK",
    "SKU-1004": "STOCKOUT_RISK",
    "SKU-1005": "PROMO_STOCK",
    "SKU-1006": "PROMO_STOCK",
    "SKU-1007": "PROMO_STOCK",
    "SKU-1008": "PROMO_STOCK",
    "SKU-1009": "REGULAR",
    "SKU-1010": "REGULAR",
    "SKU-1011": "REGULAR",
    "SKU-1012": "HEALTHY",
    "SKU-1013": "HEALTHY",
    "SKU-1014": "HEALTHY",
    "SKU-1015": "SLOW_MOVING",
    "SKU-1016": "SLOW_MOVING",
}
SKUS_BY_CLASS: dict[str, tuple[str, ...]] = {}
for _sku, _cls in CLASSIFICATION_BY_SKU.items():
    SKUS_BY_CLASS.setdefault(_cls, tuple())
    SKUS_BY_CLASS[_cls] = (*SKUS_BY_CLASS[_cls], _sku)

# Future 14-day promo calendar (D0=2026-12-28, D0..D0+13): exactly 6 rows.
# Columns: (promo_name, sku_id, start_date, end_date, uplift_pct) — single-day rows.
PROMO_EVENTS = (
    ("PROMO-001", "SKU-1005", "2026-12-29", "2026-12-29", 20),
    ("PROMO-002", "SKU-1006", "2026-12-30", "2026-12-30", 15),
    ("PROMO-003", "SKU-1007", "2026-12-31", "2026-12-31", 25),
    ("PROMO-004", "SKU-1008", "2027-01-02", "2027-01-02", 10),
    ("PROMO-005", "SKU-1001", "2027-01-03", "2027-01-03", 12),
    ("PROMO-006", "SKU-1012", "2027-01-04", "2027-01-04", 8),
)

# ---------------- aftersales / trade synthetic fixtures ----------------
TRADE_POLICY_ID = "RP-2026-12-v1"
BUYERS = tuple(f"U-400{i}" for i in range(1, 9))  # 8 synthetic buyers
CATEGORIES = (
    "electronics",
    "apparel",
    "standard",
    "beauty",
    "final_sale",
    "cross_border",
)
ITEM_UNIT_PRICE_CENTS = {
    "electronics": 4599,
    "apparel": 2599,
    "standard": 3299,
    "beauty": 1299,
    "final_sale": 7999,
    "cross_border": 1899,
}
REGIONS = (
    ("GD", ("深圳", "广州")),
    ("ZJ", ("杭州", "宁波")),
    ("JS", ("苏州", "南京")),
    ("SD", ("青岛", "济南")),
    ("FJ", ("厦门", "福州")),
    ("SC", ("成都", "绵阳")),
    ("HB", ("武汉", "宜昌")),
)
ORDER_COUNT = 120
ITEMS_PER_ORDER = 3
ITEM_COUNT = ORDER_COUNT * ITEMS_PER_ORDER  # 360 >= 260


def order_no(index: int) -> str:
    if not 1 <= index <= ORDER_COUNT:
        raise ValueError(f"order index out of range: {index}")
    return f"SO-20261120-{index:04d}"


def generate_orders() -> list[dict]:
    """Deterministic >=120 orders / >=360 items with exact payment invariants.

    Invariants per order:
      paid_cents == goods_cents - discount_cents + freight_cents
      sum(item.discount_share_cents) == discount_cents
    """
    orders: list[dict] = []
    for i in range(1, ORDER_COUNT + 1):
        buyer_id = BUYERS[(i - 1) % len(BUYERS)]
        province_code, cities = REGIONS[(i - 1) % len(REGIONS)]
        city = cities[(i - 1) % len(cities)]
        if i % 20 == 0:
            status = "CANCELLED"
        elif i % 11 == 0:
            status = "PAID"  # pending shipment (not yet shipped)
        elif i % 7 == 0:
            status = "SHIPPED"
        else:
            status = "DELIVERED"

        items: list[dict] = []
        for line_no in range(1, ITEMS_PER_ORDER + 1):
            category = CATEGORIES[(i + line_no - 2) % len(CATEGORIES)]
            unit_price = ITEM_UNIT_PRICE_CENTS[category]
            qty = 1 + ((i + line_no) % 2)  # 1 or 2
            items.append(
                {
                    "item_id": (i - 1) * ITEMS_PER_ORDER + line_no,
                    "line_no": line_no,
                    "sku_id": SKU_IDS[((i - 1) * ITEMS_PER_ORDER + line_no - 1) % len(SKU_IDS)],
                    "category": category,
                    "unit_price_cents": unit_price,
                    "qty": qty,
                    "subtotal_cents": unit_price * qty,
                    "opened": bool((i + line_no) % 2 == 0),
                }
            )

        goods_cents = sum(item["subtotal_cents"] for item in items)
        discount_cents = 0 if i % 3 == 0 else min(goods_cents - 100, (i * 13) % 2000)
        freight_cents = 0 if goods_cents >= 6000 else 599

        # Deterministic discount allocation (largest remainder to last line).
        shares = [0] * ITEMS_PER_ORDER
        if discount_cents:
            base = discount_cents // ITEMS_PER_ORDER
            shares = [base] * ITEMS_PER_ORDER
            remainder = discount_cents - base * ITEMS_PER_ORDER
            shares[-1] += remainder
        for item, share in zip(items, shares):
            item["discount_share_cents"] = share

        paid_cents = goods_cents - discount_cents + freight_cents
        assert paid_cents == goods_cents - discount_cents + freight_cents
        assert sum(shares) == discount_cents
        orders.append(
            {
                "order_no": order_no(i),
                "user_id": buyer_id,
                "status": status,
                "province_code": province_code,
                "city": city,
                "goods_cents": goods_cents,
                "discount_cents": discount_cents,
                "freight_cents": freight_cents,
                "paid_cents": paid_cents,
                "items": items,
            }
        )
    return orders


ORDERS = generate_orders()


def orders_with_zero_discount_and_free_freight() -> list[dict]:
    return [
        order for order in ORDERS
        if order["discount_cents"] == 0
        and order["freight_cents"] == 0
        and order["status"] == "DELIVERED"
    ]
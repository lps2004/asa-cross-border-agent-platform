# -*- coding: utf-8 -*-
"""engine 拆分后的展示格式化纯函数（原 engine.py 原样搬移）。"""
from __future__ import annotations

from typing import Any


def _format_cents_display(cents: Any) -> str | None:
    if not isinstance(cents, (int, float)) or isinstance(cents, bool):
        return None
    return f"${cents / 100:,.2f}"


def _format_bps_display(bps: Any) -> str | None:
    if not isinstance(bps, (int, float)) or isinstance(bps, bool):
        return None
    return f"{bps / 100:.2f}%"


def _competitor_row_display(row: dict[str, Any]) -> dict[str, Any]:
    pc = row.get("price_comparison") if isinstance(row.get("price_comparison"), dict) else {}
    display: dict[str, Any] = {}
    own_price = _format_cents_display(row.get("own_reference_price_cents"))
    if own_price is not None:
        display["own_reference_price_display"] = own_price
    own_margin = _format_bps_display(row.get("own_margin_rate_bps"))
    if own_margin is not None:
        display["own_margin_rate_display"] = own_margin
    price_display: dict[str, str] = {}
    for key, label in (
        ("lowest_price_cents", "lowest_price"),
        ("median_price_cents", "median_price"),
        ("highest_price_cents", "highest_price"),
    ):
        value = _format_cents_display(pc.get(key))
        if value is not None:
            price_display[label] = value
    for key, label in (
        ("own_vs_lowest_bps", "own_vs_lowest"),
        ("own_vs_median_bps", "own_vs_median"),
    ):
        value = _format_bps_display(pc.get(key))
        if value is not None:
            price_display[label] = value
    if price_display:
        display["price_comparison_display"] = price_display
    return display

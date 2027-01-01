# -*- coding: utf-8 -*-
"""engine 兼容导出（原 engine.py 原样搬移）。"""
from __future__ import annotations


def TradeServiceProxy(database: str | None):
    """Lazy import avoids touching trade service when only supply analysis runs."""
    from services.trade.service import TradeService

    return TradeService(database=database)

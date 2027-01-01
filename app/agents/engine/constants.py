# -*- coding: utf-8 -*-
"""engine 拆分后的模块常量（原 engine.py 原样搬移）。"""
from __future__ import annotations

_DOMAIN_ROLE_CODE = {"fulfillment": "A04", "voc": "A05", "contribution": "A06"}
ROUTE_CONFIDENCE_THRESHOLD = 0.60
_COORDINATOR_ROLE_WHITELIST = (
    "evidence", "replenishment", "fulfillment", "voc", "contribution", "synthesis", "review",
)
_DEFAULT_ROLE_TASK = {
    "evidence": "按任务简报收集只读证据与引用。",
    "replenishment": "整理补货或选品等业务规则结果、理由与数据缺口。",
    "fulfillment": "整理履约风险与只读证据。",
    "voc": "整理客户声音与投诉风险。",
    "contribution": "整理贡献与利润结构。",
    "synthesis": "基于证据生成结构化综合解读。",
    "review": "复核引用、数字与只读边界。",
}

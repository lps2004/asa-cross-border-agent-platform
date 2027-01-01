# -*- coding: utf-8 -*-
"""Deterministic M6 scene routing for analysis requests."""
from __future__ import annotations

from app.domain.errors import AppError, ErrorCode

SCENES = (
    "REPLENISHMENT", "REPLENISHMENT_PLAN", "FULFILLMENT", "VOC", "CONTRIBUTION", "JOINT",
    "KNOWLEDGE", "GRAPH", "PRODUCT_SELECTION", "COMPETITOR_DIFF",
)
DOMAIN_SCENES = ("FULFILLMENT", "VOC", "CONTRIBUTION")

_KEYWORDS: dict[str, tuple[str, ...]] = {
    "FULFILLMENT": ("履约", "延迟发货", "承诺时效", "未出库", "fulfillment", "late shipment", "outbound"),
    "VOC": ("voc", "投诉率", "客诉", "差评", "投诉订单", "满意度", "complaint"),
    "CONTRIBUTION": ("贡献", "毛利", "利润", "广告费", "费用", "contribution", "margin"),
    "PRODUCT_SELECTION": (
        "选品评估", "选品", "产品布局", "新品机会", "卖什么", "product selection", "selection candidates",
    ),
    "COMPETITOR_DIFF": (
        "竞品差异", "竞品对比", "竞品分析", "竞品调整", "调整建议", "竞争分析", "竞品",
        "competitor diff", "competitor analysis", "competitive analysis",
    ),
    "REPLENISHMENT_PLAN": ("补货规划", "补货方案", "怎么补货", "如何补货", "规划补货", "replenishment plan"),
    "REPLENISHMENT": ("补货", "断货", "库存", "安全库存", "replenish"),
    "KNOWLEDGE": ("退货政策", "知识库", "政策问答", "sop", "policy"),
    "JOINT": ("联合分析", "四类", "综合经营", "跨系统"),
    "GRAPH": ("图查询", "关系路径", "多跳", "到供应商", "采购单关系", "关联哪些订单", "哪个仓库", "nl2cypher", "cypher", "graph query"),
}


def route_scene(question: str, requested_scene: str | None = None) -> str:
    """Route a question deterministically; explicit scene wins and unknown explicit scenes fail closed."""
    if requested_scene is not None:
        scene = str(requested_scene).strip().upper()
        if scene not in SCENES:
            raise AppError(ErrorCode.PLAN_INVALID, f"unsupported analysis scene: {requested_scene}")
        return scene
    text = str(question or "").strip().lower()
    if not text:
        return "REPLENISHMENT"
    matched: list[str] = []
    # Graph relationship questions route to GRAPH before generic REPLENISHMENT keywords (inventory/库存).
    for scene in (
        "JOINT", "GRAPH", "FULFILLMENT", "VOC", "CONTRIBUTION", "COMPETITOR_DIFF", "PRODUCT_SELECTION",
        "REPLENISHMENT_PLAN", "REPLENISHMENT", "KNOWLEDGE",
    ):
        if any(k.lower() in text for k in _KEYWORDS[scene]):
            matched.append(scene)
    if "REPLENISHMENT_PLAN" in matched and "REPLENISHMENT" in matched:
        matched.remove("REPLENISHMENT")
    if "JOINT" in matched:
        return "JOINT"
    if len(matched) >= 2:
        return "JOINT"
    if matched:
        return matched[0]
    return "REPLENISHMENT"


def route_from_case(case: dict) -> str:
    """Map frozen analysis dataset subtype/domain to an analysis scene."""
    subtype = str(case.get("subtype") or "").lower()
    domain = str(case.get("domain") or "").lower()
    mapping = {
        "joint_supply": "REPLENISHMENT",
        "joint_fulfillment": "FULFILLMENT",
        "joint_voc": "VOC",
        "joint_contribution": "CONTRIBUTION",
        "agentic_rag": "KNOWLEDGE",
        "nl2sql": "JOINT",
        "isolation": "JOINT",
        "resilience": "JOINT",
        "nl2cypher": "GRAPH",
    }
    if subtype in mapping:
        return mapping[subtype]
    if domain in {"supply", "fulfillment", "voc", "contribution"}:
        return "JOINT" if domain != "supply" else "REPLENISHMENT"
    return route_scene(str(case.get("turns") or case.get("question") or ""))
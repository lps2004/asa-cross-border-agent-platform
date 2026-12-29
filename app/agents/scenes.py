# -*- coding: utf-8 -*-
"""Deterministic M6 scene routing for analysis requests."""
from __future__ import annotations

from app.domain.errors import AppError, ErrorCode

SCENES = ("REPLENISHMENT", "FULFILLMENT", "VOC", "CONTRIBUTION", "JOINT", "KNOWLEDGE")
DOMAIN_SCENES = ("FULFILLMENT", "VOC", "CONTRIBUTION")

_KEYWORDS: dict[str, tuple[str, ...]] = {
    "FULFILLMENT": ("履约", "延迟发货", "承诺时效", "未出库", "fulfillment", "late shipment", "outbound"),
    "VOC": ("voc", "投诉率", "客诉", "差评", "投诉订单", "满意度", "complaint"),
    "CONTRIBUTION": ("贡献", "毛利", "利润", "广告费", "费用", "contribution", "margin"),
    "REPLENISHMENT": ("补货", "断货", "库存", "安全库存", "replenish"),
    "KNOWLEDGE": ("退货政策", "知识库", "政策问答", "sop", "policy"),
    "JOINT": ("联合分析", "四类", "综合经营", "跨系统"),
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
    for scene in ("JOINT", "FULFILLMENT", "VOC", "CONTRIBUTION", "REPLENISHMENT", "KNOWLEDGE"):
        if any(k.lower() in text for k in _KEYWORDS[scene]):
            matched.append(scene)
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
    }
    if subtype in mapping:
        return mapping[subtype]
    if domain in {"supply", "fulfillment", "voc", "contribution"}:
        return "JOINT" if domain != "supply" else "REPLENISHMENT"
    return route_scene(str(case.get("turns") or case.get("question") or ""))
# -*- coding: utf-8 -*-
"""Deterministic bilingual VOC topic classifier (M9 UAT-26 support).

Topics: quality / damaged / wrong_item / logistics / other.
Pure rule-based, no model call, no external dependency. Supports Chinese and English
keywords, simple negation stripping, and a few combined-clause patterns. It is a
project-internal deterministic baseline; see evals/uat/voc_topic_annotation.md for
the annotation manual and the disclosure that labels are single-annotator,
project-internal with per-case evidence/rationale.
"""
from __future__ import annotations

import re
from typing import Any

TOPICS: tuple[str, ...] = ("quality", "damaged", "wrong_item", "logistics", "other")
TOPIC_LABELS = {
    "quality": "质量问题",
    "damaged": "破损/包装",
    "wrong_item": "错发/少发/漏发",
    "logistics": "物流延误/清关/配送",
    "other": "无理由/其他/中性",
}
# Deterministic tie-break priority when scores are equal (more specific fulfillment
# issues before generic complaints; other only wins by explicit score or fallback).
_TIE_PRIORITY = {"wrong_item": 4, "damaged": 3, "quality": 2, "logistics": 1, "other": 0}

_KEYWORDS: dict[str, tuple[str, ...]] = {
    "quality": (
        "发霉", "异味", "刺鼻", "变质", "有虫", "过敏", "无法开机", "没有声音",
        "失灵", "不灵敏", "开胶", "掉色", "做工很差", "做工粗糙", "质量有问题",
        "功能故障", "质量问题", "质量缺陷", "材质差", "面料差", "掉毛", "起球",
        "stopped working", "motor is dead", "no longer charges", "overheats",
        "rancid", "rash", "material feels cheap", "stitching", "fraying",
        "defective", "malfunction", "not working", "doesn't work", "does not work",
        "poor quality", "cheap material", "stopped charging",
    ),
    "damaged": (
        "压扁", "压坏", "破损", "撞凹", "凹陷", "变形", "裂了", "裂了一道",
        "开裂", "碎裂", "碎了", "碎成", "漏液", "漏了", "撒了", "撒了一地",
        "破了个洞", "破了", "划痕", "磕碰", "受潮", "包装简陋", "缓冲材料太少",
        "挤压坏", "运输损坏", "损坏", "摔坏", "破洞", "外箱", "外包装",
        "crushed", "cracked", "shattered", "dented", "leaked", "leaking",
        "spilled", "torn open", "broken during shipping", "damaged in transit",
        "damaged", "broken packaging", "packaging was broken", "transit damage",
        "arrived broken", "box arrived",
    ),
    "wrong_item": (
        "发错", "错发", "少发", "漏发", "少了一件", "少收", "漏寄", "发成了",
        "型号完全不对", "数量少了", "只收到一件", "只收到", "漏了配件",
        "配件包是空", "没有寄来", "颜色和下单", "颜色不一样", "尺码不对",
        "数量不对", "少了两瓶", "少了 2 瓶", "发错货",
        "missing", "different model", "not in the parcel", "one item is missing",
        "only one arrived", "wrong item", "wrong model", "short shipment",
        "missing item", "missing part", "missing accessory", "missing cable",
    ),
    "logistics": (
        "物流", "快递", "派送", "配送", "清关", "海关", "揽收", "转运",
        "延误", "延迟", "晚了", "太慢", "没有更新", "不更新", "没有发出",
        "未发出", "扣着", "放行", "遥遥无期", "途中", "运单", "晚到", "慢了",
        "tracking", "delivery", "courier", "carrier", "shipment", "customs",
        "clearance", "delayed", "delay", "late", "no movement", "not updated",
        "pending", "stuck", "in transit", "held my order",
    ),
    "other": (
        "无理由", "不想要", "改变主意", "拍错", "拍错了", "重复下单", "取消订单",
        "取消多出来", "发票", "优惠券", "领券", "咨询", "请问", "谢谢", "挺好",
        "满意", "表扬", "很好用", "帮朋友买", "退货流程", "单纯", "取消",
        "changed my mind", "no reason", "just asking", "invoice", "receipt",
        "thank you", "thanks", "satisfied", "works well", "item is fine",
        "keep it", "by mistake", "cancel", "wrong size", "would like to return",
    ),
}

_COMBO_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("wrong_item", "combo:order_vs_received",
     re.compile(r"(?:下单|买的是|买了).{0,60}(?:收到的却|收到的是|收到的|却是).{0,40}(?:发成|码|款|颜色|型号|不对|不一样|不同)")),
    ("wrong_item", "combo:ordered_received",
     re.compile(r"\b(?:ordered|order)\b.{0,80}\b(?:received|arrived)\b")),
    ("wrong_item", "combo:received_different",
     re.compile(r"\breceived\b.{0,40}\b(?:different|wrong)\b")),
    ("wrong_item", "combo:missing_component",
     re.compile(r"\bmissing\b.{0,40}\b(?:item|items|part|cable|accessory|charger|one of)\b")),
    ("wrong_item", "combo:only_one_arrived",
     re.compile(r"\bonly one arrived\b")),
)

# Simple negation / neutral phrases are stripped before keyword scoring so that
# e.g. "没有质量问题" or "no issues" cannot be misread as a quality complaint.
_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:没有|无|不是|并非|不存在)(?:任何)?(?:质量|功能)?问题"),
    re.compile(r"(?:不是|并非|不算)(?:质量|功能)?问题"),
    re.compile(r"没有(?:任何)?(?:破损|损坏|质量问题|功能问题)"),
    re.compile(r"包装完好"),
    re.compile(r"没有(?:发错|错发|少发|漏发)"),
    re.compile(r"(?:不是|并非)(?:发错|错发|少发|漏发)"),
    re.compile(r"物流很快|没有延误|没有延迟"),
    re.compile(r"\bno\s+(?:quality\s+)?(?:issues?|problems?)\b"),
    re.compile(r"\bnot\s+(?:a\s+)?quality\s+(?:issue|problem)\b"),
    re.compile(r"\bno\s+(?:damage|complaints?|delays?)\b"),
    re.compile(r"\bnot\s+(?:damaged|delayed)\b"),
    re.compile(r"\bpackaging\s+(?:is\s+)?intact\b"),
    re.compile(r"\bnot\s+(?:a\s+)?(?:logistics|shipping)\s+(?:issue|problem)\b"),
)


def _term_pattern(term: str) -> re.Pattern[str]:
    # ASCII boundaries prevent "late" matching "latest"; CJK terms match as substrings.
    return re.compile(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])")


_TERM_PATTERNS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    topic: tuple((term, _term_pattern(term)) for term in terms)
    for topic, terms in _KEYWORDS.items()
}


def _strip_negations(text: str) -> str:
    cleaned = text.lower()
    for pat in _NEGATION_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    return cleaned


def classify_voc_topic(text: str) -> dict[str, Any]:
    """Return {'topic','matched_terms','rationale'} deterministically."""
    raw = str(text or "").strip()
    if not raw:
        return {
            "topic": "other", "matched_terms": [],
            "rationale": "empty text: default fallback to other",
        }
    prepared = _strip_negations(raw)
    matched: dict[str, list[str]] = {t: [] for t in TOPICS}
    scores: dict[str, int] = {t: 0 for t in TOPICS}
    for topic in ("quality", "damaged", "wrong_item", "logistics", "other"):
        for term, pat in _TERM_PATTERNS[topic]:
            if pat.search(prepared):
                matched[topic].append(term)
                scores[topic] += 1
    for topic, label, pat in _COMBO_PATTERNS:
        if pat.search(prepared):
            matched[topic].append(label)
            scores[topic] += 2
    if all(scores[t] == 0 for t in TOPICS):
        return {
            "topic": "other", "matched_terms": [],
            "rationale": "no domain keyword matched: default fallback to other",
        }
    best = max(
        ("quality", "damaged", "wrong_item", "logistics", "other"),
        key=lambda t: (scores[t], _TIE_PRIORITY[t]),
    )
    terms = list(dict.fromkeys(matched[best]))
    if best == "other" and not terms:
        return {
            "topic": "other", "matched_terms": [],
            "rationale": "no complaint keyword matched: default fallback to other",
        }
    rationale = (
        f"matched {best} terms {terms}; scores="
        + ",".join(f"{t}:{scores[t]}" for t in ("quality", "damaged", "wrong_item", "logistics", "other"))
    )
    return {"topic": best, "matched_terms": terms, "rationale": rationale}
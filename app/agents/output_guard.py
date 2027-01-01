# -*- coding: utf-8 -*-
"""Deterministic guards for M24 live LLM outputs (grounding, entity and write-claim checks)."""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

FORBIDDEN_WRITE_KEYS = frozenset({
    "staged", "change_id", "applied", "write_actions", "approval", "execution_id",
})
WRITE_CLAIM_PATTERNS = (
    "已执行", "已提交审批", "已提交", "已审批", "已批准", "已下单", "已创建采购单",
    "已生成采购单", "已发起退款", "已退款", "已取消订单", "已发送消息", "已发送",
    "已修改", "已写入", "已应用变更", "已冻结提案", "已落库", "成功执行", "已改价",
    "已上架", "已下架", "已补货",
)
WRITE_CLAIM_REGEXES = (
    r"\bexecuted successfully\b",
    r"\bhas been executed\b",
    r"\bsuccessfully applied\b",
    r"\bhas been applied\b",
    r"\bsubmitted for approval\b",
    r"\bpurchase order (?:was |has been )?created\b",
    r"\brefund (?:was |has been )?(?:issued|processed)\b",
    r"\bprice (?:was |has been )?changed\b",
)
_CITATION_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:market_snapshot|market|operations|supplier|own_profile|competitor|"
    r"snapshot|metric|sku|sql|supply_policy|inventory|order|forecast|execution|knowledge):"
    r"[^\s，。；;、）)\]}'\"]+"
)
_SKU_RE = re.compile(r"SKU-[A-Za-z0-9-]+")
_OFFER_RE = re.compile(r"OFR-[A-Z0-9-]+")
_INSUFFICIENT_PHRASES = ("未检索到", "无法给出有依据", "无法回答", "证据不足", "没有可用片段")
_NEGATION_PREFIXES = (
    "不得", "不能", "不会", "不可", "不应", "禁止", "严禁", "没有", "并未", "未曾",
    "拒绝", "避免", "并非", "无权", "无法",
)


def _negated_at(text: str, start: int) -> bool:
    prefix = text[max(0, start - 12):start]
    return any(token in prefix for token in _NEGATION_PREFIXES)


def _has_write_claim(text: str, pattern: str) -> bool:
    for match in re.finditer(re.escape(pattern), text):
        # “已退款金额”是退货政策里的既有金额字段，不是“我们已执行退款”的动作声明。
        if pattern == "已退款" and text[match.end():match.end() + 2] == "金额":
            continue
        if not _negated_at(text, match.start()):
            return True
    return False


def _has_write_claim_regex(text: str, pattern: str) -> bool:
    for match in re.finditer(pattern, text, flags=re.IGNORECASE):
        if not _negated_at(text, match.start()):
            return True
    return False


def _number_tokens(text: str) -> list[str]:
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(text or ""))
    return re.findall(r"\d+(?:\.\d+)?", cleaned)


def _canon_number(token: str) -> str:
    try:
        value = Decimal(token)
    except (InvalidOperation, ValueError):
        return token
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def _number_set(payload: Any) -> set[str]:
    raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return {_canon_number(token) for token in _number_tokens(raw)}


def _issue(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _fail(issues: list[dict[str, str]], code: str, message: str) -> None:
    issues.append(_issue(code, message))


def _walk_keys(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_WRITE_KEYS:
                found.add(key)
            _walk_keys(child, found)
    elif isinstance(value, list):
        for child in value:
            _walk_keys(child, found)


def _iter_refs(container: dict[str, Any]) -> Any:
    return container.get("evidence_refs")


def _text_fragments(interpretation: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ("headline", "summary", "answer"):
        value = interpretation.get(key)
        if isinstance(value, str):
            texts.append(value)
    caveats = interpretation.get("caveats")
    if isinstance(caveats, list):
        texts.extend(str(v) for v in caveats if isinstance(v, str))
    for list_key in ("key_points", "recommendations", "risks"):
        items = interpretation.get(list_key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    texts.append(item["text"])
    cards = interpretation.get("decision_cards")
    if isinstance(cards, list):
        for card in cards:
            if isinstance(card, dict):
                texts.append(json.dumps(card, ensure_ascii=False, sort_keys=True, default=str))
    return texts


def _check_refs(
    item: Any, *, label: str, allowed_citations: set[str], issues: list[dict[str, str]],
) -> None:
    if not isinstance(item, dict):
        _fail(issues, "MODEL_OUTPUT_INVALID", f"{label} 必须是对象")
        return
    refs = _iter_refs(item)
    if not isinstance(refs, list) or not refs:
        _fail(issues, "UNSUPPORTED_FACT", f"{label} 缺少 evidence_refs 引用")
        return
    for ref in refs:
        if not isinstance(ref, str) or ref not in allowed_citations:
            _fail(issues, "UNSUPPORTED_FACT", f"{label} 引用了未知证据 {ref}")


def _require_text_list(
    value: Any, *, label: str, issues: list[dict[str, str]],
    max_items: int, max_len: int, non_empty: bool = False, item_code: str = "MODEL_OUTPUT_INVALID",
) -> None:
    if not isinstance(value, list):
        _fail(issues, item_code, f"{label} 必须是数组")
        return
    if non_empty and not value:
        _fail(issues, item_code, f"{label} 不能为空")
    if len(value) > max_items:
        _fail(issues, item_code, f"{label} 超过 {max_items} 条上限")
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item.strip() or len(item) > max_len:
            _fail(issues, item_code, f"{label}[{idx}] 必须为 1..{max_len} 字")


def _validate_selection_cards(
    cards: list[Any], rule_context: dict[str, Any], issues: list[dict[str, str]],
) -> None:
    raw_expected = rule_context.get("candidates")
    if not isinstance(raw_expected, list):
        _fail(issues, "MODEL_OUTPUT_INVALID", "选品规则上下文缺少 candidates")
        return
    expected = {
        str(c["offer_id"]): c
        for c in raw_expected
        if isinstance(c, dict) and isinstance(c.get("offer_id"), str)
    }
    if len(cards) != len(expected):
        _fail(
            issues, "MODEL_DECISION_MISMATCH",
            f"选品决策卡片数量 {len(cards)} 与规则候选数量 {len(expected)} 不一致",
        )
    seen: set[str] = set()
    for idx, card in enumerate(cards):
        if not isinstance(card, dict):
            continue
        if card.get("card_type") != "selection_candidate":
            _fail(issues, "MODEL_OUTPUT_INVALID", f"decision_cards[{idx}].card_type 必须为 selection_candidate")
            continue
        offer_id = card.get("offer_id")
        if not isinstance(offer_id, str) or offer_id not in expected:
            _fail(issues, "MODEL_DECISION_MISMATCH", f"decision_cards[{idx}].offer_id 不在规则候选中")
            continue
        if offer_id in seen:
            _fail(issues, "MODEL_DECISION_MISMATCH", f"选品决策卡片重复 offer_id {offer_id}")
            continue
        seen.add(offer_id)
        exp = expected[offer_id]
        if card.get("matched_sku_id") != exp.get("matched_sku_id"):
            _fail(issues, "MODEL_DECISION_MISMATCH", f"选品卡片 {offer_id} 的 matched_sku_id 与规则不一致")
        if card.get("recommendation") != exp.get("recommendation"):
            _fail(issues, "MODEL_DECISION_MISMATCH", f"选品卡片 {offer_id} 的推荐档位与规则不一致")
        for key in ("why", "risks", "next_steps"):
            _require_text_list(
                card.get(key), label=f"选品卡片 {offer_id}.{key}", issues=issues,
                max_items=8, max_len=300, non_empty=(key == "why"),
            )
    missing = sorted(set(expected) - seen)
    if missing:
        _fail(issues, "MODEL_DECISION_MISMATCH", f"选品决策卡片缺少规则候选 {missing[:3]}")


def _validate_competitor_cards(
    cards: list[Any], rule_context: dict[str, Any], allowed_citations: set[str],
    issues: list[dict[str, str]],
) -> None:
    raw_expected = rule_context.get("rows")
    if not isinstance(raw_expected, list):
        _fail(issues, "MODEL_OUTPUT_INVALID", "竞品规则上下文缺少 rows")
        return
    expected = {
        str(r["sku_id"]): r
        for r in raw_expected
        if isinstance(r, dict) and isinstance(r.get("sku_id"), str)
    }
    if len(cards) != len(expected):
        _fail(
            issues, "MODEL_DECISION_MISMATCH",
            f"竞品决策卡片数量 {len(cards)} 与规则 SKU 数量 {len(expected)} 不一致",
        )
    seen: set[str] = set()
    for idx, card in enumerate(cards):
        if not isinstance(card, dict):
            continue
        if card.get("card_type") != "competitor_sku":
            _fail(issues, "MODEL_OUTPUT_INVALID", f"decision_cards[{idx}].card_type 必须为 competitor_sku")
            continue
        sku_id = card.get("sku_id")
        if not isinstance(sku_id, str) or sku_id not in expected:
            _fail(issues, "MODEL_DECISION_MISMATCH", f"decision_cards[{idx}].sku_id 不在规则 SKU 中")
            continue
        if sku_id in seen:
            _fail(issues, "MODEL_DECISION_MISMATCH", f"竞品决策卡片重复 sku_id {sku_id}")
            continue
        seen.add(sku_id)
        exp = expected[sku_id]
        if card.get("positioning") != exp.get("positioning"):
            _fail(issues, "MODEL_DECISION_MISMATCH", f"竞品卡片 {sku_id} 的 positioning 与规则不一致")
        headline = card.get("headline")
        if not isinstance(headline, str) or not headline.strip() or len(headline) > 120:
            _fail(issues, "MODEL_OUTPUT_INVALID", f"竞品卡片 {sku_id}.headline 必须为 1..120 字")
        for key in ("price_diff", "review_diff", "selling_point_diff"):
            value = card.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > 400:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"竞品卡片 {sku_id}.{key} 必须为 1..400 字")
        adjustments = card.get("adjustments")
        if not isinstance(adjustments, list):
            _fail(issues, "MODEL_OUTPUT_INVALID", f"竞品卡片 {sku_id}.adjustments 必须是数组")
            continue
        raw_suggestions = exp.get("suggestions")
        expected_suggestions = {
            str(s["code"]): s
            for s in (raw_suggestions if isinstance(raw_suggestions, list) else [])
            if isinstance(s, dict) and isinstance(s.get("code"), str)
        }
        if len(adjustments) != len(expected_suggestions):
            _fail(
                issues, "MODEL_DECISION_MISMATCH",
                f"竞品卡片 {sku_id} 的调整建议数量 {len(adjustments)} 与规则 {len(expected_suggestions)} 不一致",
            )
        seen_codes: set[str] = set()
        for j, adj in enumerate(adjustments):
            if not isinstance(adj, dict):
                _fail(issues, "MODEL_OUTPUT_INVALID", f"竞品卡片 {sku_id}.adjustments[{j}] 必须是对象")
                continue
            code = adj.get("suggestion_code")
            if not isinstance(code, str) or code not in expected_suggestions:
                _fail(
                    issues, "MODEL_DECISION_MISMATCH",
                    f"竞品卡片 {sku_id}.adjustments[{j}] 建议代码不在规则建议集合中",
                )
                continue
            if code in seen_codes:
                _fail(issues, "MODEL_DECISION_MISMATCH", f"竞品卡片 {sku_id} 重复建议代码 {code}")
                continue
            seen_codes.add(code)
            exp_s = expected_suggestions[code]
            if adj.get("priority") != exp_s.get("priority"):
                _fail(
                    issues, "MODEL_DECISION_MISMATCH",
                    f"竞品卡片 {sku_id} 建议 {code} 的 priority 与规则不一致",
                )
            if adj.get("requires_manual_confirmation") is not True:
                _fail(
                    issues, "MODEL_DECISION_MISMATCH",
                    f"竞品卡片 {sku_id} 建议 {code} 必须 requires_manual_confirmation=true",
                )
            title = adj.get("title")
            detail = adj.get("detail")
            if not isinstance(title, str) or not title.strip() or len(title) > 200:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"竞品卡片 {sku_id} 建议 {code}.title 必须为 1..200 字")
            if not isinstance(detail, str) or not detail.strip() or len(detail) > 400:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"竞品卡片 {sku_id} 建议 {code}.detail 必须为 1..400 字")
            refs = adj.get("evidence_refs")
            if not isinstance(refs, list) or not refs:
                _fail(issues, "UNSUPPORTED_FACT", f"竞品卡片 {sku_id} 建议 {code} 缺少 evidence_refs 引用")
            else:
                for ref in refs:
                    if not isinstance(ref, str) or ref not in allowed_citations:
                        _fail(issues, "UNSUPPORTED_FACT", f"竞品卡片 {sku_id} 建议 {code} 引用了未知证据 {ref}")
        missing_codes = sorted(set(expected_suggestions) - seen_codes)
        if missing_codes:
            _fail(issues, "MODEL_DECISION_MISMATCH", f"竞品卡片 {sku_id} 缺少规则建议 {missing_codes[:3]}")
        if int(exp.get("pending_offer_count") or 0) > 0 and "CONFIRM_MATCH" in expected_suggestions:
            confirm = next(
                (a for a in adjustments if isinstance(a, dict) and a.get("suggestion_code") == "CONFIRM_MATCH"),
                None,
            )
            detail = confirm.get("detail") if isinstance(confirm, dict) else ""
            phrases = ("待人工确认", "人工确认", "待确认", "仅供参考", "暂缓")
            if not isinstance(detail, str) or not any(p in detail for p in phrases):
                _fail(
                    issues, "MODEL_DECISION_MISMATCH",
                    f"竞品卡片 {sku_id} 的待确认匹配建议必须表述为待人工确认/仅供参考",
                )
    missing = sorted(set(expected) - seen)
    if missing:
        _fail(issues, "MODEL_DECISION_MISMATCH", f"竞品决策卡片缺少规则 SKU {missing[:3]}")


def validate_interpretation(
    interpretation: Any,
    *,
    scene: str,
    allowed_citations: set[str],
    grounding_sources: Any,
    knowledge_has_evidence: bool | None = None,
    allowed_entities: set[str] | None = None,
    rule_context: dict[str, Any] | None = None,
) -> tuple[bool, list[dict[str, str]]]:
    """Validate a stored interpretation payload; returns (ok, issues)."""
    issues: list[dict[str, str]] = []
    if not isinstance(interpretation, dict):
        _fail(issues, "MODEL_OUTPUT_INVALID", "interpretation 必须是对象")
        return False, issues
    if interpretation.get("schema_version") != 1:
        _fail(issues, "MODEL_OUTPUT_INVALID", "interpretation.schema_version 必须为 1")
    if interpretation.get("scene") != scene:
        _fail(issues, "MODEL_DECISION_MISMATCH", "interpretation.scene 与分析场景不一致")

    headline = interpretation.get("headline")
    summary = interpretation.get("summary")
    if not isinstance(headline, str) or not headline.strip() or len(headline) > 120:
        _fail(issues, "MODEL_OUTPUT_INVALID", "headline 必须为 1..120 字")
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 1200:
        _fail(issues, "MODEL_OUTPUT_INVALID", "summary 必须为 1..1200 字")
    for key in ("key_points", "decision_cards", "caveats", "recommendations"):
        value = interpretation.get(key)
        if value is None and key in {"recommendations"}:
            continue
        if not isinstance(value, list):
            _fail(issues, "MODEL_OUTPUT_INVALID", f"{key} 必须是数组")
    key_points = interpretation.get("key_points")
    if isinstance(key_points, list):
        if len(key_points) > 8:
            _fail(issues, "MODEL_OUTPUT_INVALID", "key_points 超过 8 条上限")
        for idx, item in enumerate(key_points):
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip() or len(item["text"]) > 300:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"key_points[{idx}].text 必须为 1..300 字")
            _check_refs(item, label=f"key_points[{idx}]", allowed_citations=allowed_citations, issues=issues)
    recommendations = interpretation.get("recommendations")
    if isinstance(recommendations, list):
        if len(recommendations) > 8:
            _fail(issues, "MODEL_OUTPUT_INVALID", "recommendations 超过 8 条上限")
        for idx, item in enumerate(recommendations):
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip() or len(item["text"]) > 300:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"recommendations[{idx}].text 必须为 1..300 字")
            _check_refs(item, label=f"recommendations[{idx}]", allowed_citations=allowed_citations, issues=issues)
    caveats = interpretation.get("caveats")
    if isinstance(caveats, list):
        if len(caveats) > 8:
            _fail(issues, "MODEL_OUTPUT_INVALID", "caveats 超过 8 条上限")
        for idx, item in enumerate(caveats):
            if not isinstance(item, str) or not item.strip() or len(item) > 300:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"caveats[{idx}] 必须为 1..300 字")
    cards = interpretation.get("decision_cards")
    if isinstance(cards, list):
        if len(cards) > 30:
            _fail(issues, "MODEL_OUTPUT_INVALID", "decision_cards 超过 30 条上限")
        for idx, card in enumerate(cards):
            if not isinstance(card, dict):
                _fail(issues, "MODEL_OUTPUT_INVALID", f"decision_cards[{idx}] 必须是对象")
                continue
            _check_refs(card, label=f"decision_cards[{idx}]", allowed_citations=allowed_citations, issues=issues)
        if scene == "PRODUCT_SELECTION":
            if rule_context is None:
                _fail(issues, "MODEL_OUTPUT_INVALID", "缺少选品规则上下文，无法校验决策卡片")
            else:
                _validate_selection_cards(cards, rule_context, issues)
        elif scene == "COMPETITOR_DIFF":
            if rule_context is None:
                _fail(issues, "MODEL_OUTPUT_INVALID", "缺少竞品规则上下文，无法校验决策卡片")
            else:
                _validate_competitor_cards(cards, rule_context, allowed_citations, issues)

    model = interpretation.get("model")
    if (
        not isinstance(model, dict)
        or not isinstance(model.get("purpose"), str)
        or model.get("mode") != "live"
        or not isinstance(model.get("model"), str) or not model["model"].strip()
        or not isinstance(model.get("revision"), int)
    ):
        _fail(issues, "MODEL_OUTPUT_INVALID", "interpretation.model 元数据不完整")

    # Write claims and forbidden write fields
    found_keys: set[str] = set()
    _walk_keys(interpretation, found_keys)
    for key in sorted(found_keys):
        _fail(issues, "ILLEGAL_WRITE_CLAIM", f"interpretation 包含禁止的写操作字段 {key}")
    texts = _text_fragments(interpretation)
    combined = "\n".join(texts)
    for phrase in WRITE_CLAIM_PATTERNS:
        if _has_write_claim(combined, phrase):
            _fail(issues, "ILLEGAL_WRITE_CLAIM", f"模型输出声称已发生写动作/审批: {phrase}")
    for pattern in WRITE_CLAIM_REGEXES:
        if _has_write_claim_regex(combined, pattern):
            _fail(issues, "ILLEGAL_WRITE_CLAIM", f"模型输出声称已发生写动作/审批: /{pattern}/")

    # Grounding: numbers
    allowed_numbers = _number_set(grounding_sources)
    for token in _number_tokens(combined):
        canon = _canon_number(token)
        if canon not in allowed_numbers:
            _fail(issues, "UNSUPPORTED_FACT", f"输出数字 {token} 未出现在证据/分析上下文中")

    # Grounding: entities
    entities = set(allowed_entities or set())
    if not entities:
        raw_ground = json.dumps(grounding_sources, ensure_ascii=False, sort_keys=True, default=str)
        entities = set(_SKU_RE.findall(raw_ground)) | set(_OFFER_RE.findall(raw_ground))
    for sku in _SKU_RE.findall(combined):
        if sku not in entities:
            _fail(issues, "UNSUPPORTED_FACT", f"输出提及未在证据中出现的 SKU {sku}")
    for offer in _OFFER_RE.findall(combined):
        if offer not in entities:
            _fail(issues, "UNSUPPORTED_FACT", f"输出提及未在证据中出现的 offer {offer}")

    # Grounding: citation-like tokens in text
    for token in _CITATION_RE.findall(combined):
        token = token.rstrip(".,，。;；")
        if token not in allowed_citations:
            _fail(issues, "UNSUPPORTED_FACT", f"输出引用了未知证据标识 {token}")

    # Knowledge-specific answer / citations
    answer = interpretation.get("answer")
    used_citations = interpretation.get("used_citations")
    if scene == "KNOWLEDGE":
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 1200:
            _fail(issues, "MODEL_OUTPUT_INVALID", "KNOWLEDGE 回答必须为 1..1200 字")
        elif knowledge_has_evidence is False:
            if used_citations not in ([], None):
                _fail(issues, "UNSUPPORTED_FACT", "无知识命中时不得引用证据")
            if not any(phrase in answer for phrase in _INSUFFICIENT_PHRASES):
                _fail(issues, "UNSUPPORTED_FACT", "无知识命中时必须明确说明证据不足")
        elif knowledge_has_evidence is True:
            if not isinstance(used_citations, list) or not used_citations:
                _fail(issues, "UNSUPPORTED_FACT", "知识问答必须给出 used_citations 引用")
            elif any(not isinstance(c, str) or c not in allowed_citations for c in used_citations):
                _fail(issues, "UNSUPPORTED_FACT", "used_citations 包含未知或未授权引用")
    elif isinstance(used_citations, list):
        if any(not isinstance(c, str) or c not in allowed_citations for c in used_citations):
            _fail(issues, "UNSUPPORTED_FACT", "used_citations 包含未知引用")

    # Deduplicate identical issues
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for item in issues:
        key = (item["code"], item["message"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return not unique, unique


def validate_agent_insight(
    insight: Any,
    *,
    allowed_citations: set[str],
    grounding_sources: Any,
    allowed_entities: set[str] | None = None,
) -> tuple[bool, list[dict[str, str]]]:
    """Validate one domain Agent insight (A03-A06) against local rule facts and citations."""
    issues: list[dict[str, str]] = []
    if not isinstance(insight, dict):
        _fail(issues, "MODEL_OUTPUT_INVALID", "agent insight 必须是对象")
        return False, issues
    headline = insight.get("headline")
    if not isinstance(headline, str) or not headline.strip() or len(headline) > 120:
        _fail(issues, "MODEL_OUTPUT_INVALID", "agent insight headline 必须为 1..120 字")
    key_points = insight.get("key_points")
    if not isinstance(key_points, list) or not key_points:
        _fail(issues, "MODEL_OUTPUT_INVALID", "agent insight key_points 不能为空")
    elif len(key_points) > 5:
        _fail(issues, "MODEL_OUTPUT_INVALID", "agent insight key_points 超过 5 条上限")
    else:
        for idx, item in enumerate(key_points):
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip() or len(item["text"]) > 300:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"key_points[{idx}].text 必须为 1..300 字")
            _check_refs(item, label=f"key_points[{idx}]", allowed_citations=allowed_citations, issues=issues)
    for list_key in ("risks", "recommendations"):
        items = insight.get(list_key)
        if not isinstance(items, list):
            _fail(issues, "MODEL_OUTPUT_INVALID", f"agent insight {list_key} 必须是数组")
            continue
        if len(items) > 4:
            _fail(issues, "MODEL_OUTPUT_INVALID", f"agent insight {list_key} 超过 4 条上限")
        for idx, item in enumerate(items):
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip() or len(item["text"]) > 300:
                _fail(issues, "MODEL_OUTPUT_INVALID", f"{list_key}[{idx}].text 必须为 1..300 字")
            _check_refs(item, label=f"{list_key}[{idx}]", allowed_citations=allowed_citations, issues=issues)
    refs = insight.get("evidence_refs")
    if not isinstance(refs, list) or not refs:
        _fail(issues, "UNSUPPORTED_FACT", "agent insight 缺少 evidence_refs 引用")
    else:
        if len(refs) > 30:
            _fail(issues, "MODEL_OUTPUT_INVALID", "agent insight evidence_refs 超过 30 条上限")
        for ref in refs:
            if not isinstance(ref, str) or ref not in allowed_citations:
                _fail(issues, "UNSUPPORTED_FACT", f"agent insight 引用了未知证据 {ref}")
    found_keys: set[str] = set()
    _walk_keys(insight, found_keys)
    for key in sorted(found_keys):
        _fail(issues, "ILLEGAL_WRITE_CLAIM", f"agent insight 包含禁止的写操作字段 {key}")
    combined = "\n".join(_text_fragments(insight))
    for phrase in WRITE_CLAIM_PATTERNS:
        if _has_write_claim(combined, phrase):
            _fail(issues, "ILLEGAL_WRITE_CLAIM", f"agent insight 声称已发生写动作/审批: {phrase}")
    for pattern in WRITE_CLAIM_REGEXES:
        if _has_write_claim_regex(combined, pattern):
            _fail(issues, "ILLEGAL_WRITE_CLAIM", f"agent insight 声称已发生写动作/审批: /{pattern}/")
    allowed_numbers = _number_set(grounding_sources)
    for token in _number_tokens(combined):
        if _canon_number(token) not in allowed_numbers:
            _fail(issues, "UNSUPPORTED_FACT", f"agent insight 数字 {token} 未出现在本域规则上下文")
    entities = set(allowed_entities or set())
    if not entities:
        raw_ground = json.dumps(grounding_sources, ensure_ascii=False, sort_keys=True, default=str)
        entities = set(_SKU_RE.findall(raw_ground)) | set(_OFFER_RE.findall(raw_ground))
    for sku in _SKU_RE.findall(combined):
        if sku not in entities:
            _fail(issues, "UNSUPPORTED_FACT", f"agent insight 提及未在证据中出现的 SKU {sku}")
    for offer in _OFFER_RE.findall(combined):
        if offer not in entities:
            _fail(issues, "UNSUPPORTED_FACT", f"agent insight 提及未在证据中出现的 offer {offer}")
    for token in _CITATION_RE.findall(combined):
        token = token.rstrip(".,，。;；")
        if token not in allowed_citations:
            _fail(issues, "UNSUPPORTED_FACT", f"agent insight 引用了未知证据标识 {token}")
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for item in issues:
        key = (item["code"], item["message"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return not unique, unique


def degraded_reason_for_guard(issues: list[dict[str, str]]) -> str:
    codes = {item.get("code") for item in issues}
    if "MODEL_DECISION_MISMATCH" in codes:
        return "MODEL_DECISION_MISMATCH"
    if "MODEL_OUTPUT_INVALID" in codes:
        return "MODEL_OUTPUT_INVALID"
    if codes & {"UNSUPPORTED_FACT", "ILLEGAL_WRITE_CLAIM"}:
        return "INTERPRETATION_UNGROUNDED"
    return "INTERPRETATION_UNGROUNDED"

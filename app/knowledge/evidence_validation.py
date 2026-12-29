# -*- coding: utf-8 -*-
"""M6 evidence validation: reject model output citing unknown evidence or contradicting rule amounts."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

_AMOUNT_KEYS = (
    "amount", "amount_cents", "total_cost_cents", "contribution", "contribution_margin",
    "suggested_qty", "rate", "rate_percent", "value",
)
_UNKNOWN_CLASS = {"", "UNKNOWN", "UNCLASSIFIED", "N/A", "NONE"}


def _collect_refs(output: dict[str, Any]) -> tuple[list[Any], list[str]]:
    refs: list[Any] = []
    fields: list[str] = []
    for key in ("citations", "evidence_ids", "evidence_refs", "chunks", "used_chunks", "evidenceId"):
        if key in output:
            value = output[key]
            fields.append(key)
            if isinstance(value, (list, tuple)):
                refs.extend(value)
            else:
                refs.append(value)
    return refs, fields


def _num_equal(left: Any, right: Any) -> bool:
    try:
        return Decimal(str(left).strip()) == Decimal(str(right).strip())
    except (InvalidOperation, ValueError):
        return str(left).strip() == str(right).strip()


def validate_model_evidence(
    output: Any, evidence_ids: Any, rule_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate model output against the current-round evidence set and deterministic rule result."""
    issues: list[dict[str, str]] = []
    if not isinstance(output, dict):
        return {"valid": False, "issues": [{"code": "OUTPUT_INVALID", "message": "model output must be an object"}]}
    known = {str(x) for x in (evidence_ids or [])}
    refs, fields = _collect_refs(output)
    if fields:
        if not refs:
            issues.append({"code": "CITATION_MISSING", "message": "模型输出未提供可核验引用"})
        for ref in refs:
            if isinstance(ref, dict):
                ref = ref.get("evidence_id") or ref.get("chunk_id") or ref.get("citation") or ""
            if str(ref) not in known:
                issues.append({
                    "code": "EVIDENCE_NOT_FOUND",
                    "message": f"模型引用不存在于本轮证据集: {ref}",
                })
    view: dict[str, Any] = dict(output)
    if isinstance(output.get("result"), dict):
        view.update(output["result"])
    if rule_result and isinstance(rule_result, dict):
        for key in _AMOUNT_KEYS:
            if key in view and key in rule_result and view[key] is not None and rule_result[key] is not None:
                if not _num_equal(view[key], rule_result[key]):
                    issues.append({
                        "code": "AMOUNT_MISMATCH",
                        "message": f"{key} 与规则结果不一致: model={view[key]} rule={rule_result[key]}",
                    })
        if "classification" in view and view["classification"] is not None:
            rule_cls = str(rule_result.get("classification") or "").strip()
            model_cls = str(view["classification"]).strip()
            if rule_cls.upper() in _UNKNOWN_CLASS and model_cls.upper() not in _UNKNOWN_CLASS:
                issues.append({
                    "code": "UNKNOWN_CLASSIFICATION",
                    "message": "规则未分类时模型不得冒充已分类",
                })
            elif rule_cls and model_cls.upper() not in _UNKNOWN_CLASS and model_cls != rule_cls:
                issues.append({
                    "code": "CLASSIFICATION_MISMATCH",
                    "message": f"classification 与规则结果不一致: model={model_cls} rule={rule_cls}",
                })
    return {"valid": not issues, "issues": issues}


def apply_evidence_validation(
    model_output: Any, evidence_ids: Any, rule_result: dict[str, Any] | None,
    fallback: dict[str, Any],
) -> dict[str, Any]:
    """Use model output only when valid; otherwise fall back to deterministic rule result."""
    check = validate_model_evidence(model_output, evidence_ids, rule_result)
    if check["valid"]:
        return {"result": model_output, "used_model": True, "fallback_reason": None,
                "issues": [], "validation": check}
    return {
        "result": fallback, "used_model": False,
        "fallback_reason": check["issues"][0]["code"] if check["issues"] else "INVALID_MODEL_OUTPUT",
        "issues": check["issues"], "validation": check,
    }
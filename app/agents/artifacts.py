# -*- coding: utf-8 -*-
"""Typed artifact contracts for M3 multi-agent analysis (JSON Schema Draft 2020-12)."""
from __future__ import annotations

from typing import Any

import jsonschema

from app.domain.errors import AppError, ErrorCode

ARTIFACT_KINDS = (
    "EVIDENCE_BUNDLE",
    "ANALYSIS_REPORT",
    "PROPOSAL_BRIEF",
    "EXECUTION_RESULT",
    "REVIEW_VERDICT",
)


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_EVIDENCE_ITEM = _obj({
    "type": {"type": "string", "enum": ["METRIC", "KNOWLEDGE", "SQL", "GRAPH"]},
    "source_id": {"type": "string", "minLength": 1, "maxLength": 120},
    "source_version": {"type": "string", "minLength": 1, "maxLength": 64},
    "citation": {"type": "string", "minLength": 1, "maxLength": 160},
    "summary": {"type": "string", "minLength": 1, "maxLength": 500},
    "payload": {"type": "object"},
}, ["type", "source_id", "source_version", "citation", "summary"])

_ISSUE = _obj({
    "code": {"type": "string", "minLength": 1, "maxLength": 64},
    "message": {"type": "string", "minLength": 1, "maxLength": 300},
}, ["code", "message"])

_FINDING = _obj({
    "sku_id": {"type": "string", "pattern": "^SKU-[A-Za-z0-9-]+$"},
    "classification": {"type": "string", "minLength": 1, "maxLength": 32},
    "suggested_qty": {"type": "integer", "minimum": 0},
    "transport": {"type": "string", "minLength": 1, "maxLength": 16},
    "est_cost_cents": {"type": "integer", "minimum": 0},
    "citation": {"type": "string", "minLength": 1, "maxLength": 160},
}, ["sku_id", "classification", "suggested_qty", "transport", "est_cost_cents", "citation"])

_SELECTION_RECOMMENDATIONS = ["PRIORITIZE", "TEST", "WATCH", "AVOID", "INCOMPLETE"]
_SELECTION_DIMENSIONS = ["demand", "competition", "margin", "supply", "risk"]

_SELECTION_FINDING = _obj({
    "offer_id": {"type": "string", "pattern": "^OFR-[A-Z0-9-]+$", "maxLength": 48},
    "matched_sku_id": {"type": ["string", "null"], "maxLength": 48},
    "recommendation": {"type": "string", "enum": _SELECTION_RECOMMENDATIONS},
    "score_total": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "citation": {"type": "string", "minLength": 1, "maxLength": 160},
}, ["offer_id", "matched_sku_id", "recommendation", "score_total", "citation"])

_SELECTION_CANDIDATE = _obj({
    "offer_id": {"type": "string", "pattern": "^OFR-[A-Z0-9-]+$", "maxLength": 48},
    "matched_sku_id": {"type": ["string", "null"], "maxLength": 48},
    "recommendation": {"type": "string", "enum": _SELECTION_RECOMMENDATIONS},
    "score_total": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "score_breakdown": {"type": "object"},
    "missing_dimensions": {
        "type": "array", "uniqueItems": True,
        "items": {"type": "string", "enum": _SELECTION_DIMENSIONS},
    },
}, ["offer_id", "matched_sku_id", "recommendation", "score_total", "score_breakdown", "missing_dimensions"])

_SELECTION_BLOCK = _obj({
    "snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_as_of": {"type": "string", "minLength": 1, "maxLength": 40},
    "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    "weights": {
        "type": "object",
        "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 100},
    },
    "candidates": {"type": "array", "items": _SELECTION_CANDIDATE},
    "disclaimer": {"type": "string", "minLength": 1, "maxLength": 400},
}, [
    "snapshot_id", "market_snapshot_id", "market_as_of", "window_days",
    "weights", "candidates", "disclaimer",
])

_COMPETITOR_POSITIONINGS = ["PREMIUM", "PARITY", "VALUE", "UNKNOWN"]
_COMPETITOR_SUGGESTION_CODES = [
    "CONFIRM_MATCH", "PRICE_REVIEW", "PRICE_ADVANTAGE", "MARGIN_GUARD", "PROMO_CHECK",
    "REVIEW_BENCHMARK", "SELLING_POINT_TEST", "SELLING_POINT_AMPLIFY",
]

_COMPETITOR_ROW = _obj({
    "sku_id": {"type": "string", "pattern": "^SKU-[A-Za-z0-9-]+$", "maxLength": 48},
    "positioning": {"type": "string", "enum": _COMPETITOR_POSITIONINGS},
    "price_gap_vs_lowest_bps": {"type": ["integer", "null"]},
    "suggestion_codes": {
        "type": "array", "uniqueItems": True,
        "items": {"type": "string", "enum": _COMPETITOR_SUGGESTION_CODES},
    },
    "pending_match_count": {"type": "integer", "minimum": 0},
}, ["sku_id", "positioning", "price_gap_vs_lowest_bps", "suggestion_codes", "pending_match_count"])

_COMPETITOR_BLOCK = _obj({
    "snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_as_of": {"type": "string", "minLength": 1, "maxLength": 40},
    "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
    "match_confidence_threshold": {"type": "number", "minimum": 0, "maximum": 1},
    "high_priority_suggestion_count": {"type": "integer", "minimum": 0},
    "rows": {"type": "array", "items": _COMPETITOR_ROW},
    "pending_match_count": {"type": "integer", "minimum": 0},
    "unmatched_offer_count": {"type": "integer", "minimum": 0},
    "disclaimer": {"type": "string", "minLength": 1, "maxLength": 400},
}, [
    "snapshot_id", "market_snapshot_id", "market_as_of", "window_days", "policy_version",
    "match_confidence_threshold", "high_priority_suggestion_count", "rows", "pending_match_count",
    "unmatched_offer_count", "disclaimer",
])

_COMPETITOR_FINDING = _obj({
    "sku_id": {"type": "string", "pattern": "^SKU-[A-Za-z0-9-]+$", "maxLength": 48},
    "positioning": {"type": "string", "enum": _COMPETITOR_POSITIONINGS},
    "suggestion_codes": {
        "type": "array", "uniqueItems": True,
        "items": {"type": "string", "enum": _COMPETITOR_SUGGESTION_CODES},
    },
    "citation": {"type": "string", "minLength": 1, "maxLength": 160},
}, ["sku_id", "positioning", "suggestion_codes", "citation"])

_METRIC = _obj({
    "metric_key": {"type": "string", "minLength": 1, "maxLength": 64},
    "value": {"type": "string", "minLength": 1, "maxLength": 64},
    "unit": {"type": "string", "minLength": 1, "maxLength": 24},
    "citation": {"type": "string", "minLength": 1, "maxLength": 160},
}, ["metric_key", "value", "unit", "citation"])

_PLANNING_BLOCKED_SKU = _obj({
    "sku_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "block_reasons": {
        "type": "array", "minItems": 1,
        "items": {"type": "string", "minLength": 1, "maxLength": 64},
    },
}, ["sku_id", "block_reasons"])

_PLANNING_SUPPLIER_RISK = _obj({
    "supplier_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "supplier_name": {"type": "string", "minLength": 1, "maxLength": 120},
    "status": {"type": "string", "minLength": 1, "maxLength": 40},
    "score": {"type": ["number", "null"]},
    "on_time_rate_bps": {"type": ["integer", "null"]},
    "sample_size": {"type": "integer", "minimum": 0},
    "min_sample": {"type": "integer", "minimum": 1},
    "overdue_po_count": {"type": "integer", "minimum": 0},
    "qc_exception_po_count": {"type": "integer", "minimum": 0},
    "qty_discrepancy_po_count": {"type": "integer", "minimum": 0},
    "risk_notes": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 300}},
}, [
    "supplier_id", "supplier_name", "status", "score", "on_time_rate_bps",
    "sample_size", "min_sample", "overdue_po_count", "qc_exception_po_count",
    "qty_discrepancy_po_count", "risk_notes",
])

_PLANNING_BLOCK = _obj({
    "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
    "base_summary": {"type": "string", "minLength": 1, "maxLength": 600},
    "blocked_sku_ids": {
        "type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 48},
    },
    "blocked_skus": {"type": "array", "items": _PLANNING_BLOCKED_SKU},
    "supplier_risks": {"type": "array", "items": _PLANNING_SUPPLIER_RISK},
    "risk_notes": {
        "type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 300},
    },
    "recommended_actions": {
        "type": "array", "minItems": 1,
        "items": {"type": "string", "minLength": 1, "maxLength": 300},
    },
    "scope_basis": {"type": "string", "minLength": 1, "maxLength": 64},
}, [
    "policy_version", "base_summary", "blocked_sku_ids", "blocked_skus",
    "supplier_risks", "risk_notes", "recommended_actions", "scope_basis",
])

ARTIFACT_SCHEMAS: dict[str, dict[str, Any]] = {
    "EVIDENCE_BUNDLE": _obj({
        "items": {"type": "array", "items": _EVIDENCE_ITEM},
        "gaps": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 120}},
        "quality": _obj({
            "snapshot_id": {"type": "string", "minLength": 1, "maxLength": 24},
            "snapshot_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "status": {"type": "string", "enum": ["READY"]},
        }, ["snapshot_id", "snapshot_hash", "status"]),
    }, ["items", "gaps", "quality"]),
    "ANALYSIS_REPORT": _obj({
        "title": {"type": "string", "minLength": 1, "maxLength": 160},
        "summary": {"type": "string", "minLength": 1, "maxLength": 1200},
        "facts": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 400}},
        "hypotheses": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 400}},
        "limitations": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1, "maxLength": 400}},
        "findings": {"type": "array", "items": {"anyOf": [_FINDING, _SELECTION_FINDING, _COMPETITOR_FINDING]}},
        "metrics": {"type": "array", "items": _METRIC},
        "citations": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "minLength": 1, "maxLength": 160}},
        "scope": _obj({
            "tenant_id": {"type": "string", "minLength": 1, "maxLength": 24},
            "env_id": {"type": "string", "minLength": 1, "maxLength": 24},
            "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
            "sku_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 48}},
            "snapshot_id": {"type": "string", "minLength": 1, "maxLength": 24},
            "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
            "as_of": {"type": "string", "minLength": 1, "maxLength": 40},
            "market_snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
        }, ["tenant_id", "env_id", "warehouse_id", "sku_ids", "snapshot_id", "policy_version", "as_of"]),
        "evidence_bundle_artifact_id": {"type": "string", "minLength": 1, "maxLength": 24},
        "proposal_brief_artifact_id": {"type": "string", "minLength": 1, "maxLength": 24},
        "revision": {"type": "integer", "minimum": 0, "maximum": 1},
        "revision_notes": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 300}},
    }, [
        "title", "summary", "facts", "hypotheses", "limitations", "findings", "metrics",
        "citations", "scope", "evidence_bundle_artifact_id", "proposal_brief_artifact_id",
        "revision", "revision_notes",
    ]),
    "PROPOSAL_BRIEF": {
        "oneOf": [
            _obj({
                "action": {"type": "string", "enum": ["replenishment"]},
                "domain": {"type": "string", "enum": ["supply"]},
                "target": _obj({
                    "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
                    "sku_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 48}},
                }, ["warehouse_id", "sku_ids"]),
                "params": _obj({
                    "suggestions": {
                        "type": "array",
                        "items": _obj({
                            "sku_id": {"type": "string"},
                            "classification": {"type": "string"},
                            "suggested_qty": {"type": "integer", "minimum": 1},
                            "transport": {"type": "string", "enum": ["air", "sea"]},
                            "est_cost_cents": {"type": "integer", "minimum": 1},
                        }, ["sku_id", "classification", "suggested_qty", "transport", "est_cost_cents"]),
                    },
                    "total_cost_cents": {"type": "integer", "minimum": 0},
                    "budget_cents": {"type": "integer", "minimum": 1},
                    "budget_ok": {"type": "boolean"},
                    "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
                    "planning": _PLANNING_BLOCK,
                }, ["suggestions", "total_cost_cents", "budget_cents", "budget_ok", "policy_version"]),
                "calc_id": {"type": "string", "minLength": 1, "maxLength": 32},
                "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
                "snapshot_version": {"type": "integer", "minimum": 1},
                "snapshot_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "expected_payload_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 160}},
            }, [
                "action", "domain", "target", "params", "calc_id", "policy_version",
                "snapshot_version", "snapshot_hash", "expected_payload_hash", "evidence_refs",
            ]),
            _obj({
                "action": {"type": "string", "enum": ["fulfillment", "voc", "contribution", "joint"]},
                "domain": {"type": "string", "enum": ["fulfillment", "voc", "contribution", "joint"]},
                "target": _obj({
                    "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
                    "sku_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 48}},
                }, ["warehouse_id", "sku_ids"]),
                "params": _obj({
                    "status": {"type": "string", "enum": ["OK", "BLOCKED"]},
                    "metrics": {"type": "array", "items": _METRIC},
                    "facts": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 400}},
                }, ["status", "metrics", "facts"]),
                "calc_id": {"type": "string", "minLength": 1, "maxLength": 32},
                "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
                "snapshot_version": {"type": "integer", "minimum": 1},
                "snapshot_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "expected_payload_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 160}},
            }, [
                "action", "domain", "target", "params", "calc_id", "policy_version",
                "snapshot_version", "snapshot_hash", "expected_payload_hash", "evidence_refs",
            ]),
            _obj({
                "action": {"type": "string", "enum": ["product_selection"]},
                "domain": {"type": "string", "enum": ["product_selection"]},
                "target": _obj({
                    "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
                    "sku_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 48}},
                }, ["warehouse_id"]),
                "params": _obj({
                    "selection": _SELECTION_BLOCK,
                }, ["selection"]),
                "calc_id": {"type": "string", "minLength": 1, "maxLength": 32},
                "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
                "snapshot_version": {"type": "integer", "minimum": 1},
                "snapshot_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "expected_payload_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 160}},
            }, [
                "action", "domain", "target", "params", "calc_id", "policy_version",
                "snapshot_version", "snapshot_hash", "expected_payload_hash", "evidence_refs",
            ]),
            _obj({
                "action": {"type": "string", "enum": ["competitor_diff"]},
                "domain": {"type": "string", "enum": ["competitor_diff"]},
                "target": _obj({
                    "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
                    "sku_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 48}},
                }, ["warehouse_id"]),
                "params": _obj({
                    "competitor": _COMPETITOR_BLOCK,
                }, ["competitor"]),
                "calc_id": {"type": "string", "minLength": 1, "maxLength": 32},
                "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
                "snapshot_version": {"type": "integer", "minimum": 1},
                "snapshot_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "expected_payload_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 160}},
            }, [
                "action", "domain", "target", "params", "calc_id", "policy_version",
                "snapshot_version", "snapshot_hash", "expected_payload_hash", "evidence_refs",
            ]),
        ],
    },
    "EXECUTION_RESULT": _obj({
        "status": {"type": "string", "enum": ["SUCCEEDED", "FAILED", "UNKNOWN"]},
        "change_id": {"type": "string", "minLength": 1, "maxLength": 32},
        "execution_id": {"type": "string", "minLength": 1, "maxLength": 24},
        "receipt": {"type": "object"},
        "verify_summary": {"type": "array", "items": {"type": "string", "maxLength": 300}},
    }, ["status", "change_id", "execution_id"]),
    "REVIEW_VERDICT": _obj({
        "verdict": {"type": "string", "enum": ["PASS", "REVISE", "INSUFFICIENT"]},
        "issues": {"type": "array", "items": _ISSUE},
        "hard_checks": _obj({
            "ok": {"type": "boolean"},
            "issues": {"type": "array", "items": _ISSUE},
        }, ["ok", "issues"]),
        "reviewed_artifact_id": {"type": "string", "minLength": 1, "maxLength": 24},
    }, ["verdict", "issues", "hard_checks", "reviewed_artifact_id"]),
}


def validate_artifact(kind: str, payload: Any) -> dict[str, Any]:
    schema = ARTIFACT_SCHEMAS.get(kind)
    if schema is None:
        raise AppError(ErrorCode.ARTIFACT_INVALID, f"unknown artifact kind: {kind}")
    if not isinstance(payload, dict):
        raise AppError(ErrorCode.ARTIFACT_INVALID, f"{kind} payload must be an object")
    try:
        jsonschema.Draft202012Validator(schema).validate(payload)
    except jsonschema.ValidationError as exc:
        raise AppError(ErrorCode.ARTIFACT_INVALID, f"{kind} failed schema validation at {exc.json_path}") from exc
    return payload
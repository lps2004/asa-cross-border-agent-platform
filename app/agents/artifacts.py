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
    "ANALYSIS_DETAIL",
    "AGENT_INSIGHT",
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

_INTERPRETATION_POINT = _obj({
    "text": {"type": "string", "minLength": 1, "maxLength": 300},
    "evidence_refs": {
        "type": "array", "maxItems": 30,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
}, ["text", "evidence_refs"])

_INTERPRETATION = _obj({
    "schema_version": {"type": "integer", "const": 1},
    "scene": {
        "type": "string",
        "enum": [
            "REPLENISHMENT", "REPLENISHMENT_PLAN", "FULFILLMENT", "VOC", "CONTRIBUTION",
            "JOINT", "KNOWLEDGE", "GRAPH", "PRODUCT_SELECTION", "COMPETITOR_DIFF",
        ],
    },
    "headline": {"type": "string", "minLength": 1, "maxLength": 120},
    "summary": {"type": "string", "minLength": 1, "maxLength": 1200},
    "key_points": {"type": "array", "maxItems": 8, "items": _INTERPRETATION_POINT},
    "recommendations": {"type": "array", "maxItems": 8, "items": _INTERPRETATION_POINT},
    "decision_cards": {"type": "array", "maxItems": 30, "items": {"type": "object"}},
    "caveats": {
        "type": "array", "maxItems": 8,
        "items": {"type": "string", "minLength": 1, "maxLength": 300},
    },
    "answer": {"type": "string", "minLength": 1, "maxLength": 1200},
    "used_citations": {
        "type": "array", "maxItems": 20, "uniqueItems": True,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
    "model": _obj({
        "purpose": {"type": "string", "minLength": 1, "maxLength": 64},
        "mode": {"type": "string", "enum": ["live"]},
        "model": {"type": "string", "minLength": 1, "maxLength": 160},
        "revision": {"type": "integer", "minimum": 0, "maximum": 1},
    }, ["purpose", "mode", "model", "revision"]),
}, ["schema_version", "scene", "headline", "summary", "key_points", "decision_cards", "caveats", "model"])

_DETAIL_SELECTION_CANDIDATE = _obj({
    "offer_id": {"type": "string", "pattern": "^OFR-[A-Z0-9-]+$", "maxLength": 48},
    "matched_sku_id": {"type": ["string", "null"], "maxLength": 48},
    "title": {"type": "string", "maxLength": 300},
    "category": {"type": "string", "maxLength": 100},
    "platform_label": {"type": "string", "maxLength": 80},
    "competitor_name": {"type": "string", "maxLength": 120},
    "price_cents": {"type": "integer", "minimum": 0},
    "currency": {"type": "string", "maxLength": 8},
    "rating": {"type": ["number", "null"]},
    "review_count": {"type": ["integer", "null"], "minimum": 0},
    "recommendation": {"type": "string", "enum": _SELECTION_RECOMMENDATIONS},
    "score_total": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "score_breakdown": _obj({
        "demand": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
        "competition": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
        "margin": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
        "supply": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
        "risk": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    }, ["demand", "competition", "margin", "supply", "risk"]),
    "missing_dimensions": {
        "type": "array", "uniqueItems": True,
        "items": {"type": "string", "enum": _SELECTION_DIMENSIONS},
    },
    "margin_rate_bps": {"type": ["integer", "null"]},
    "data_gaps": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 600}},
    "reasons": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 600}},
    "citations": {
        "type": "array", "maxItems": 40,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
    "source_ref": {"type": "string", "maxLength": 300},
    "data_origin": {"type": "string", "maxLength": 80},
    "collected_at": {"type": "string", "maxLength": 40},
}, [
    "offer_id", "matched_sku_id", "title", "category", "platform_label", "competitor_name",
    "price_cents", "currency", "rating", "review_count", "recommendation", "score_total",
    "score_breakdown", "missing_dimensions", "margin_rate_bps", "data_gaps", "reasons",
    "citations", "source_ref", "data_origin", "collected_at",
])

_DETAIL_SELECTION = _obj({
    "scene": {"type": "string", "const": "PRODUCT_SELECTION"},
    "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_as_of": {"type": "string", "minLength": 1, "maxLength": 40},
    "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
    "candidates": {"type": "array", "maxItems": 50, "items": _DETAIL_SELECTION_CANDIDATE},
    "citations": {
        "type": "array", "maxItems": 100,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
}, [
    "scene", "warehouse_id", "market_snapshot_id", "market_as_of", "window_days",
    "policy_version", "candidates", "citations",
])

_DETAIL_COMPETITOR_SUGGESTION = _obj({
    "code": {"type": "string", "enum": _COMPETITOR_SUGGESTION_CODES},
    "priority": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"]},
    "title": {"type": "string", "maxLength": 200},
    "detail": {"type": "string", "maxLength": 500},
    "requires_manual_confirmation": {"type": "boolean"},
    "evidence_refs": {
        "type": "array", "maxItems": 12,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
    "related_offer_ids": {
        "type": "array", "maxItems": 12,
        "items": {"type": "string", "maxLength": 48},
    },
}, [
    "code", "priority", "title", "detail", "requires_manual_confirmation",
    "evidence_refs", "related_offer_ids",
])

_DETAIL_COMPETITOR_ROW = _obj({
    "sku_id": {"type": "string", "pattern": "^SKU-[A-Za-z0-9-]+$", "maxLength": 48},
    "product_title": {"type": "string", "maxLength": 300},
    "category": {"type": "string", "maxLength": 100},
    "own_reference_price_cents": {"type": ["integer", "null"], "minimum": 0},
    "own_reference_price_basis": {"type": ["string", "null"], "maxLength": 80},
    "own_margin_rate_bps": {"type": ["integer", "null"]},
    "positioning": {"type": "string", "enum": _COMPETITOR_POSITIONINGS},
    "confirmed_offer_count": {"type": "integer", "minimum": 0},
    "pending_offer_count": {"type": "integer", "minimum": 0},
    "confirmed_offer_ids": {
        "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 48},
    },
    "pending_offer_ids": {
        "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 48},
    },
    "price_comparison": _obj({
        "status": {"type": "string", "minLength": 1, "maxLength": 40},
        "lowest_price_cents": {"type": ["integer", "null"]},
        "lowest_price_offer_id": {"type": ["string", "null"], "maxLength": 48},
        "median_price_cents": {"type": ["integer", "null"]},
        "highest_price_cents": {"type": ["integer", "null"]},
        "own_vs_lowest_bps": {"type": ["integer", "null"]},
        "own_vs_median_bps": {"type": ["integer", "null"]},
        "positioning": {"type": ["string", "null"], "maxLength": 40},
    }, [
        "status", "lowest_price_cents", "lowest_price_offer_id", "median_price_cents",
        "highest_price_cents", "own_vs_lowest_bps", "own_vs_median_bps", "positioning",
    ]),
    "review_comparison": _obj({
        "status": {"type": "string", "minLength": 1, "maxLength": 40},
        "max_rating": {"type": ["number", "null"]},
        "max_review_count": {"type": ["integer", "null"]},
        "total_review_count": {"type": ["integer", "null"]},
        "own_rating_available": {"type": "boolean"},
    }, ["status", "max_rating", "max_review_count", "total_review_count", "own_rating_available"]),
    "selling_point_comparison": _obj({
        "status": {"type": "string", "minLength": 1, "maxLength": 40},
        "own_selling_points": {
            "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 160},
        },
        "offers_with_points_count": {"type": "integer", "minimum": 0},
        "common_points": {
            "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 160},
        },
        "unique_to_own": {
            "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 160},
        },
        "competitor_exclusive_points": {
            "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 160},
        },
    }, [
        "status", "own_selling_points", "offers_with_points_count", "common_points",
        "unique_to_own", "competitor_exclusive_points",
    ]),
    "suggestions": {"type": "array", "maxItems": 20, "items": _DETAIL_COMPETITOR_SUGGESTION},
    "data_gaps": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 600}},
    "citations": {
        "type": "array", "maxItems": 40,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
}, [
    "sku_id", "product_title", "category", "own_reference_price_cents", "own_reference_price_basis",
    "own_margin_rate_bps", "positioning", "confirmed_offer_count", "pending_offer_count",
    "confirmed_offer_ids", "pending_offer_ids", "price_comparison", "review_comparison",
    "selling_point_comparison", "suggestions", "data_gaps", "citations",
])

_DETAIL_COMPETITOR_QUEUE_ITEM = _obj({
    "offer_id": {"type": "string", "maxLength": 48},
    "title": {"type": "string", "maxLength": 300},
    "competitor_name": {"type": "string", "maxLength": 120},
    "platform_label": {"type": "string", "maxLength": 80},
    "matched_sku_id": {"type": ["string", "null"], "maxLength": 48},
    "match_confidence": {"type": ["number", "null"]},
    "threshold": {"type": ["number", "null"]},
    "price_cents": {"type": ["integer", "null"]},
    "currency": {"type": "string", "maxLength": 8},
    "reason_code": {"type": "string", "maxLength": 80},
    "confirmation_required": {"type": "boolean"},
}, [
    "offer_id", "title", "competitor_name", "platform_label", "matched_sku_id",
    "match_confidence", "threshold", "price_cents", "currency", "reason_code",
    "confirmation_required",
])

_DETAIL_COMPETITOR_UNMATCHED = _obj({
    "offer_id": {"type": "string", "maxLength": 48},
    "title": {"type": "string", "maxLength": 300},
    "competitor_name": {"type": "string", "maxLength": 120},
    "matched_sku_id": {"type": ["string", "null"], "maxLength": 48},
    "price_cents": {"type": ["integer", "null"]},
    "reason": {"type": "string", "maxLength": 120},
}, ["offer_id", "title", "competitor_name", "matched_sku_id", "price_cents", "reason"])

_DETAIL_COMPETITOR = _obj({
    "scene": {"type": "string", "const": "COMPETITOR_DIFF"},
    "warehouse_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_snapshot_id": {"type": "string", "minLength": 1, "maxLength": 48},
    "market_as_of": {"type": "string", "minLength": 1, "maxLength": 40},
    "window_days": {"type": "integer", "minimum": 7, "maximum": 90},
    "policy_version": {"type": "string", "minLength": 1, "maxLength": 24},
    "match_confidence_threshold": {"type": "number", "minimum": 0, "maximum": 1},
    "high_priority_suggestion_count": {"type": "integer", "minimum": 0},
    "pending_match_count": {"type": "integer", "minimum": 0},
    "unmatched_offer_count": {"type": "integer", "minimum": 0},
    "rows": {"type": "array", "maxItems": 50, "items": _DETAIL_COMPETITOR_ROW},
    "manual_confirmation_queue": {
        "type": "array", "maxItems": 100, "items": _DETAIL_COMPETITOR_QUEUE_ITEM,
    },
    "unmatched_offers": {
        "type": "array", "maxItems": 100, "items": _DETAIL_COMPETITOR_UNMATCHED,
    },
    "citations": {
        "type": "array", "maxItems": 200,
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
    },
}, [
    "scene", "warehouse_id", "market_snapshot_id", "market_as_of", "window_days",
    "policy_version", "match_confidence_threshold", "high_priority_suggestion_count",
    "pending_match_count", "unmatched_offer_count", "rows", "manual_confirmation_queue",
    "unmatched_offers", "citations",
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
        "query_plan": _obj({
            "stage": {"type": "string", "enum": ["initial", "replan"]},
            "source": {
                "type": "string",
                "enum": [
                    "llm", "rule_fallback", "rule",
                    "replan_llm", "replan_rule_fallback", "replan_rule",
                ],
            },
            "subquestions": {
                "type": "array", "maxItems": 5,
                "items": {"type": "string", "minLength": 1, "maxLength": 200},
            },
            "queries": {
                "type": "array", "minItems": 1, "maxItems": 3,
                "items": {"type": "string", "minLength": 1, "maxLength": 200},
            },
            "tools": {
                "type": "array", "maxItems": 5,
                "items": {"type": "string", "minLength": 1, "maxLength": 64},
            },
        }, ["stage", "source", "subquestions", "queries", "tools"]),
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
        "interpretation": _INTERPRETATION,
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
    "ANALYSIS_DETAIL": {"oneOf": [_DETAIL_SELECTION, _DETAIL_COMPETITOR]},
    "AGENT_INSIGHT": _obj({
        "schema_version": {"type": "integer", "const": 1},
        "scene": {"type": "string", "minLength": 1, "maxLength": 64},
        "domain": {"type": "string", "minLength": 1, "maxLength": 64},
        "role_code": {"type": "string", "enum": ["A03", "A04", "A05", "A06"]},
        "headline": {"type": "string", "minLength": 1, "maxLength": 120},
        "key_points": {
            "type": "array", "minItems": 1, "maxItems": 5, "items": _INTERPRETATION_POINT,
        },
        "risks": {"type": "array", "maxItems": 4, "items": _INTERPRETATION_POINT},
        "recommendations": {"type": "array", "maxItems": 4, "items": _INTERPRETATION_POINT},
        "evidence_refs": {
            "type": "array", "minItems": 1, "maxItems": 30,
            "items": {"type": "string", "minLength": 1, "maxLength": 160},
        },
        "degraded": {"type": "boolean"},
        "degraded_reason": {"type": ["string", "null"], "maxLength": 64},
        "model": _obj({
            "purpose": {
                "type": "string",
                "enum": [
                    "a03_domain_insight", "a04_domain_insight",
                    "a05_domain_insight", "a06_domain_insight",
                ],
            },
            "mode": {"type": "string", "enum": ["live", "rule_fallback"]},
            "model": {"type": "string", "minLength": 1, "maxLength": 160},
        }, ["purpose", "mode", "model"]),
    }, [
        "schema_version", "scene", "domain", "role_code", "headline", "key_points",
        "risks", "recommendations", "evidence_refs", "degraded", "degraded_reason", "model",
    ]),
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
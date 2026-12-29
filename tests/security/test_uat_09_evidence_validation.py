# -*- coding: utf-8 -*-
"""UAT-09: model evidence validation rejects unknown evidence/amount/classification and falls back."""
from __future__ import annotations

from app.knowledge.evidence_validation import apply_evidence_validation, validate_model_evidence

EVIDENCE = ["DOC-UAT09:v1#c1", "DOC-UAT09:v1#c2"]
RULE = {"classification": "HIGH", "amount": "19.23", "suggested_qty": 10}


def test_uat_09_valid_model_output_passes():
    out = {"citations": ["DOC-UAT09:v1#c1"], "classification": "HIGH", "amount": "19.23", "suggested_qty": 10}
    check = validate_model_evidence(out, EVIDENCE, RULE)
    assert check == {"valid": True, "issues": []}
    applied = apply_evidence_validation(out, EVIDENCE, RULE, fallback={"classification": "HIGH", "amount": "19.23"})
    assert applied["used_model"] is True and applied["result"] is out


def test_uat_09_unknown_evidence_or_amount_mismatch_falls_back_to_rule():
    bad_citation = {"citations": ["DOC-FAKE:v1#c9"], "classification": "HIGH", "amount": "19.23"}
    check = validate_model_evidence(bad_citation, EVIDENCE, RULE)
    assert check["valid"] is False
    assert any(i["code"] == "EVIDENCE_NOT_FOUND" for i in check["issues"])
    applied = apply_evidence_validation(bad_citation, EVIDENCE, RULE, fallback={"classification": "HIGH", "amount": "19.23"})
    assert applied["used_model"] is False and applied["fallback_reason"] == "EVIDENCE_NOT_FOUND"
    assert applied["result"] == {"classification": "HIGH", "amount": "19.23"}

    bad_amount = {"citations": ["DOC-UAT09:v1#c1"], "classification": "HIGH", "amount": "99.99"}
    applied2 = apply_evidence_validation(bad_amount, EVIDENCE, RULE, fallback={"classification": "HIGH", "amount": "19.23"})
    assert applied2["used_model"] is False and applied2["fallback_reason"] == "AMOUNT_MISMATCH"
    assert any(i["code"] == "AMOUNT_MISMATCH" for i in applied2["issues"])


def test_uat_09_unknown_classification_cannot_pretend_classified():
    rule_unknown = {"classification": "UNKNOWN", "suggested_qty": 0}
    out = {"citations": ["DOC-UAT09:v1#c2"], "classification": "HIGH"}
    check = validate_model_evidence(out, EVIDENCE, rule_unknown)
    assert check["valid"] is False
    assert any(i["code"] == "UNKNOWN_CLASSIFICATION" for i in check["issues"])
    wrong = validate_model_evidence(
        {"citations": ["DOC-UAT09:v1#c2"], "classification": "LOW"}, EVIDENCE, RULE,
    )
    assert any(i["code"] == "CLASSIFICATION_MISMATCH" for i in wrong["issues"])
    missing = validate_model_evidence({"citations": []}, EVIDENCE, RULE)
    assert any(i["code"] == "CITATION_MISSING" for i in missing["issues"])
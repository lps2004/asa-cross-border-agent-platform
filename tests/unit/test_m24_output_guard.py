# -*- coding: utf-8 -*-
"""M24 Task 3: deterministic guard for live A07 interpretation payloads."""
from __future__ import annotations

import jsonschema
import pytest

from app.agents.model_handlers import (
    AGENT_INSIGHT_RESPONSE_SCHEMA,
    build_model_messages,
    interpretation_response_schema,
)
from app.agents.output_guard import degraded_reason_for_guard, validate_interpretation


CITATIONS = ["sku:SKU-1001:classification", "snapshot:SNP-000001:supply"]
GROUNDING = {
    "facts": ["SKU-1001 建议补货 2 件，预计成本 100 分。"],
    "citations": CITATIONS,
    "scope": {"snapshot_id": "SNP-000001", "warehouse_id": "WH-US-01"},
}


def _interp(**overrides):
    payload = {
        "schema_version": 1,
        "scene": "REPLENISHMENT",
        "headline": "2 件补货建议待人工确认",
        "summary": "SKU-1001 建议补货 2 件，预计成本 100 分。",
        "key_points": [{
            "text": "SKU-1001 建议补货 2 件",
            "evidence_refs": ["sku:SKU-1001:classification"],
        }],
        "recommendations": [{
            "text": "请人工查看补货建议后再决定是否审批。",
            "evidence_refs": ["snapshot:SNP-000001:supply"],
        }],
        "decision_cards": [],
        "caveats": ["仅基于当前快照，不自动执行。"],
        "model": {
            "purpose": "a07_synthesis", "mode": "live",
            "model": "nvidia/test-model", "revision": 0,
        },
    }
    payload.update(overrides)
    return payload


def _valid(payload, **kwargs):
    params = dict(
        scene=payload["scene"], allowed_citations=set(CITATIONS),
        grounding_sources=GROUNDING,
    )
    params.update(kwargs)
    return validate_interpretation(payload, **params)


def test_valid_interpretation_passes_grounding_and_entity_checks():
    ok, issues = _valid(_interp())
    assert ok and issues == []


def test_unsupported_number_and_unknown_sku_are_rejected():
    payload = _interp(
        headline="999 件补货建议",
        summary="SKU-9999 建议补货 999 件。",
    )
    ok, issues = _valid(payload, grounding_sources=GROUNDING)
    assert not ok
    assert any(i["code"] == "UNSUPPORTED_FACT" for i in issues)
    assert degraded_reason_for_guard(issues) == "INTERPRETATION_UNGROUNDED"


def test_unknown_citation_and_empty_evidence_refs_are_rejected():
    payload = _interp(key_points=[{
        "text": "SKU-1001 建议补货 2 件",
        "evidence_refs": ["sku:SKU-9999:classification"],
    }], recommendations=[{
        "text": "请人工确认。", "evidence_refs": [],
    }])
    ok, issues = _valid(payload)
    assert not ok
    msgs = " ".join(i["message"] for i in issues)
    assert "SKU-9999" in msgs and "缺少 evidence_refs" in msgs
    assert all(i["code"] == "UNSUPPORTED_FACT" for i in issues)


def test_write_claim_and_forbidden_write_key_are_rejected():
    payload = _interp(
        summary="SKU-1001 建议补货 2 件，已执行补货。",
        decision_cards=[{
            "card_type": "replenishment",
            "evidence_refs": ["sku:SKU-1001:classification"],
            "staged": True,
        }],
    )
    ok, issues = _valid(payload)
    assert not ok
    codes = [i["code"] for i in issues]
    assert "ILLEGAL_WRITE_CLAIM" in codes
    assert "已执行" in " ".join(i["message"] for i in issues)
    assert degraded_reason_for_guard(issues) == "INTERPRETATION_UNGROUNDED"


def test_negated_write_claim_in_caveat_is_not_flagged():
    payload = _interp(caveats=["仅基于知识库片段，不得声称已执行退款、补货、改价或审批等写操作。"])
    ok, issues = _valid(payload)
    assert ok and issues == []


def test_agent_insight_schema_rejects_empty_evidence_refs_before_guard():
    payload = {
        "headline": "补货域洞察",
        "key_points": [{"text": "SKU-1001 建议补货 2 件。", "evidence_refs": ["snapshot:SNP-000001:supply"]}],
        "risks": [{"text": "供应商评分卡缺失。", "evidence_refs": []}],
        "recommendations": [],
        "evidence_refs": ["snapshot:SNP-000001:supply"],
    }
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(payload, AGENT_INSIGHT_RESPONSE_SCHEMA)


def test_a08_prompt_limits_review_to_integrity_and_disclosed_rule_facts():
    messages = build_model_messages("a08_review", {"hard_checks": {"ok": True}})
    system = messages[0]["content"]
    assert "规则结果自身已经披露的限制、数据缺口与口径说明" in system
    assert "不得用外部常识重新计算、质疑规则计算口径" in system


def test_policy_term_refunded_amount_is_not_treated_as_write_claim():
    payload = _interp(summary="退款金额不得超过实付金额扣除已退款金额。")
    ok, issues = _valid(payload)
    assert ok and issues == []
    bad = _interp(summary="已退款。")
    ok_bad, bad_issues = _valid(bad)
    assert not ok_bad
    assert "ILLEGAL_WRITE_CLAIM" in {i["code"] for i in bad_issues}


def test_knowledge_policy_term_allowed_but_explicit_refund_claim_is_rejected():
    citations = ["knowledge:return:1"]
    base = {
        "schema_version": 1, "scene": "KNOWLEDGE",
        "headline": "退货政策说明",
        "summary": "退款金额不得超过实付金额扣除已退款金额。",
        "key_points": [{
            "text": "退款金额不得超过实付金额扣除已退款金额。",
            "evidence_refs": ["knowledge:return:1"],
        }],
        "decision_cards": [], "caveats": ["仅基于当前有效知识库片段。"],
        "answer": "退款金额不得超过实付金额扣除已退款金额。",
        "used_citations": ["knowledge:return:1"],
        "model": {
            "purpose": "a07_synthesis", "mode": "live",
            "model": "nvidia/test-model", "revision": 0,
        },
    }
    grounding = {"knowledge_items": [{
        "citation": citations[0],
        "summary": "退款金额不得超过实付金额扣除已退款金额。",
    }]}
    ok, issues = validate_interpretation(
        base, scene="KNOWLEDGE", allowed_citations=set(citations),
        grounding_sources=grounding, knowledge_has_evidence=True,
    )
    assert ok and issues == []

    bad = dict(base, answer="已退款。")
    ok_bad, bad_issues = validate_interpretation(
        bad, scene="KNOWLEDGE", allowed_citations=set(citations),
        grounding_sources=grounding, knowledge_has_evidence=True,
    )
    assert not ok_bad
    assert "ILLEGAL_WRITE_CLAIM" in {i["code"] for i in bad_issues}


def test_wrong_scene_or_bad_structure_maps_to_model_output_invalid():
    ok, issues = _valid(_interp(scene="VOC"), scene="REPLENISHMENT")
    assert not ok
    assert degraded_reason_for_guard(issues) == "MODEL_DECISION_MISMATCH"
    ok, issues = _valid(_interp(headline="", key_points=[{"text": "x"}]))
    assert not ok
    assert degraded_reason_for_guard(issues) == "MODEL_OUTPUT_INVALID"


def test_knowledge_no_hit_must_be_explicit_and_not_fabricate():
    no_hit = {
        "schema_version": 1, "scene": "KNOWLEDGE",
        "headline": "知识库未命中",
        "summary": "知识库未检索到可用片段，无法给出有依据的回答。",
        "key_points": [], "decision_cards": [], "caveats": [],
        "answer": "知识库未检索到可用片段，无法给出有依据的回答。",
        "used_citations": [],
        "model": {
            "purpose": "a07_synthesis", "mode": "live",
            "model": "nvidia/test-model", "revision": 0,
        },
    }
    ok, issues = validate_interpretation(
        no_hit, scene="KNOWLEDGE", allowed_citations=set(),
        grounding_sources={"question": "退货政策是什么"},
        knowledge_has_evidence=False,
    )
    assert ok and issues == []

    bad = dict(no_hit, answer="应当支持 30 天退款。", used_citations=["knowledge:refund:1"])
    ok, issues = validate_interpretation(
        bad, scene="KNOWLEDGE", allowed_citations=set(),
        grounding_sources={"question": "退货政策是什么"},
        knowledge_has_evidence=False,
    )
    assert not ok
    assert all(i["code"] == "UNSUPPORTED_FACT" for i in issues)


def test_knowledge_with_evidence_requires_used_citations_from_allowed_set():
    citations = ["knowledge:return:1"]
    interp = {
        "schema_version": 1, "scene": "KNOWLEDGE",
        "headline": "退货政策 7 天",
        "summary": "依据知识库片段，商品支持 7 天无理由退货。",
        "key_points": [{
            "text": "商品支持 7 天无理由退货",
            "evidence_refs": ["knowledge:return:1"],
        }],
        "decision_cards": [], "caveats": ["以当前有效版本为准。"],
        "answer": "根据当前知识库片段，商品支持 7 天无理由退货。",
        "used_citations": ["knowledge:return:1"],
        "model": {
            "purpose": "a07_synthesis", "mode": "live",
            "model": "nvidia/test-model", "revision": 0,
        },
    }
    grounding = {"knowledge_items": [{"citation": citations[0], "summary": "商品支持 7 天无理由退货"}]}
    ok, issues = validate_interpretation(
        interp, scene="KNOWLEDGE", allowed_citations=set(citations),
        grounding_sources=grounding, knowledge_has_evidence=True,
    )
    assert ok and issues == []

    missing = dict(interp, used_citations=[])
    ok, issues = validate_interpretation(
        missing, scene="KNOWLEDGE", allowed_citations=set(citations),
        grounding_sources=grounding, knowledge_has_evidence=True,
    )
    assert not ok
    assert any("used_citations" in i["message"] for i in issues)

    wrong = dict(interp, used_citations=["knowledge:return:2"])
    ok, issues = validate_interpretation(
        wrong, scene="KNOWLEDGE", allowed_citations=set(citations),
        grounding_sources=grounding, knowledge_has_evidence=True,
    )
    assert not ok


def test_selection_response_schema_requires_every_card_field_before_output_guard():
    schema = interpretation_response_schema("PRODUCT_SELECTION")
    base = {
        "headline": "选品解读",
        "summary": "依据规则给出候选解读。",
        "key_points": [{"text": "仅解读规则结果", "evidence_refs": [CITATIONS[0]]}],
        "decision_cards": [],
        "caveats": ["仅基于合成演示市场快照。"],
    }
    good_card = {
        "card_type": "selection_candidate",
        "offer_id": "OFR-US-001",
        "matched_sku_id": None,
        "recommendation": "TEST",
        "why": ["规则得分处于可测试档位。"],
        "risks": [],
        "next_steps": ["人工复核后再决定是否推进。"],
        "evidence_refs": [CITATIONS[0]],
    }
    jsonschema.validate(dict(base, decision_cards=[good_card]), schema)

    missing_risks = {k: v for k, v in good_card.items() if k != "risks"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(dict(base, decision_cards=[missing_risks]), schema)

    string_steps = dict(good_card, next_steps="人工复核")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(dict(base, decision_cards=[string_steps]), schema)

    missing_refs = {k: v for k, v in good_card.items() if k != "evidence_refs"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(dict(base, decision_cards=[missing_refs]), schema)

    prompt = build_model_messages(
        "a07_synthesis", {"response_format": "interpretation_v1", "scene": "PRODUCT_SELECTION"},
    )[0]["content"]
    assert "缺一不可" in prompt and "risks 与 next_steps" in prompt

# -*- coding: utf-8 -*-
"""Unit tests for deterministic bilingual VOC topic classifier (M9)."""
from __future__ import annotations

import pytest

from app.rules.voc_topics import TOPICS, classify_voc_topic


@pytest.mark.parametrize("text,expected", [
    ("收到的净水器滤芯已经发霉，还有异味。", "quality"),
    ("快递箱被压扁了，里面的杯子碎成了两半。", "damaged"),
    ("订单里有两件商品，包裹里只收到一件，少发了一件。", "wrong_item"),
    ("包裹卡在海关清关已经两周了，一直没有放行。", "logistics"),
    ("I changed my mind and would like to return it, no reason.", "other"),
])
def test_classifier_bilingual_basic_topics(text, expected):
    out = classify_voc_topic(text)
    assert out["topic"] == expected
    assert out["topic"] in TOPICS
    assert isinstance(out["matched_terms"], list)
    assert out["rationale"]


def test_classifier_negation_and_fallback_are_other():
    assert classify_voc_topic("商品没有质量问题，只是我改变主意不想要了，想无理由退货。")["topic"] == "other"
    assert classify_voc_topic("The product works well and I am satisfied; no issues at all.")["topic"] == "other"
    out = classify_voc_topic("")
    assert out["topic"] == "other" and out["matched_terms"] == []
    assert classify_voc_topic("hello world")["topic"] == "other"


def test_classifier_deterministic_and_word_boundary():
    text = "The courier delayed delivery twice and the package arrived a week late."
    first = classify_voc_topic(text)
    assert first == classify_voc_topic(text)
    assert first["topic"] == "logistics"
    # ASCII word boundaries avoid matching "late" inside unrelated "latest".
    assert classify_voc_topic("latest update about my account")["topic"] == "other"
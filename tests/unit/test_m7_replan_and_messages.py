# -*- coding: utf-8 -*-
"""M7-T2 unit: typed collaboration messages + replan DAG versioning."""
from __future__ import annotations

import copy

import pytest

from app.agents.dag import build_dag, build_replan_dag
from app.agents.messaging import (
    ALLOWED_MESSAGE_TYPES,
    message_dedup_key,
    validate_message,
)
from app.domain.errors import AppError, ErrorCode


def _valid(**overrides):
    base = {
        "analysis_id": "ANL-000001", "plan_version": 2, "seq": 7,
        "from_role": "coordinator", "to_role": "evidence",
        "message_type": "replan_request", "payload": {"gaps": ["KNOWLEDGE_NO_HIT"]},
    }
    base.update(overrides)
    return base


def test_validate_message_accepts_typed_payload_and_computes_stable_dedup_key():
    msg = validate_message(_valid())
    assert msg["message_type"] == "replan_request"
    k1 = message_dedup_key("ANL-000001", 2, 7, "coordinator", "evidence", "replan_request")
    k2 = message_dedup_key("ANL-000001", 2, 7, "coordinator", "evidence", "replan_request")
    k3 = message_dedup_key("ANL-000001", 1, 7, "coordinator", "evidence", "replan_request")
    assert k1 == k2 and k1 != k3 and len(k1) <= 160
    assert {"replan_request", "replan_plan", "evidence_conflict", "domain_result"} <= set(ALLOWED_MESSAGE_TYPES)


@pytest.mark.parametrize("bad", [
    {"message_type": "free_form_instruction"},
    {"payload": "please do anything"},
    {"seq": 0},
    {"plan_version": 3},
    {"to_role": "unknown_role"},
    {"extra": "forbidden"},
    {"message_type": "task_assignment", "from_role": "evidence"},
    {"message_type": "replan_plan", "from_role": "synthesis"},
])
def test_validate_message_rejects_unknown_or_illegal_messages(bad):
    with pytest.raises(AppError) as exc:
        validate_message(_valid(**bad))
    assert exc.value.code in {ErrorCode.INVALID_ARGUMENT, ErrorCode.ROLE_VIOLATION}


def test_build_replan_dag_creates_version_2_and_rejects_second_replan():
    base = build_dag("JOINT")
    assert base["plan_version"] == 1
    replan = build_replan_dag("JOINT", previous_version=1, reason="evidence_conflict")
    assert replan["plan_version"] == 2
    assert replan["reason"] == "evidence_conflict"
    assert replan["active_roles"] == base["active_roles"]
    assert copy.deepcopy(replan) == replan
    with pytest.raises(AppError) as exc:
        build_replan_dag("JOINT", previous_version=2)
    assert exc.value.code == ErrorCode.PLAN_INVALID
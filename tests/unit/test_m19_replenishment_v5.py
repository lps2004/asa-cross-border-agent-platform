# -*- coding: utf-8 -*-
"""M19 unit tests: SP-2027-04-v5 replenishment demand validity (inherits v4 math)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.domain.errors import AppError
from app.rules.replenishment_v4 import ReplenishmentPolicyV4
from app.rules.replenishment_v5 import (
    DEFAULT_PROPOSAL_TTL_MINUTES,
    DEFAULT_URGENT_PROPOSAL_TTL_MINUTES,
    V5_POLICY_VERSION,
    ReplenishmentPolicyV5,
)


def test_v5_defaults_version_and_inherited_v4_knobs():
    policy = ReplenishmentPolicyV5()
    assert policy.version == V5_POLICY_VERSION == "SP-2027-04-v5"
    assert policy.proposal_ttl_minutes == DEFAULT_PROPOSAL_TTL_MINUTES == 240
    assert policy.urgent_proposal_ttl_minutes == DEFAULT_URGENT_PROPOSAL_TTL_MINUTES == 60
    data = policy.to_dict()
    assert data["version"] == "SP-2027-04-v5"
    assert data["proposal_ttl_minutes"] == 240
    assert data["urgent_proposal_ttl_minutes"] == 60
    # v5 does not alter v4 calculation knobs.
    assert data["horizon_days"] == 14
    assert data["promo_uplift_bps"] == 2500
    assert data["plan_budget_cents"] == 300000


def test_v5_from_v4_copies_all_calculation_fields_and_overrides_only_version():
    base = ReplenishmentPolicyV4(sea_days=35, air_days=5, plan_budget_cents=310000)
    v5 = ReplenishmentPolicyV5.from_v4(base)
    assert v5.version == V5_POLICY_VERSION
    assert v5.sea_days == 35 and v5.air_days == 5 and v5.plan_budget_cents == 310000
    assert v5.proposal_ttl_minutes == 240
    custom = ReplenishmentPolicyV5.from_v4(base, proposal_ttl_minutes=120, urgent_proposal_ttl_minutes=30)
    assert custom.proposal_ttl_minutes == 120 and custom.urgent_proposal_ttl_minutes == 30
    assert custom.sea_days == 35


def test_v5_ttl_standard_vs_urgent_and_fallback():
    policy = ReplenishmentPolicyV5()
    assert policy.ttl_for_lines([{"order_urgent": False, "arrival_after_stockout": False}]) == (240, "STANDARD")
    assert policy.ttl_for_lines([]) == (240, "STANDARD")
    assert policy.ttl_for_lines([{"order_urgent": True}]) == (60, "URGENT")
    assert policy.ttl_for_lines([{"arrival_after_stockout": True}]) == (60, "URGENT")
    # Legacy v1 stage suggestions expose classification only; STOCKOUT_RISK is treated as urgent.
    assert policy.ttl_for_lines([{"classification": "STOCKOUT_RISK"}]) == (60, "URGENT")
    assert policy.ttl_for_lines([
        {"order_urgent": False, "classification": "REGULAR"},
        {"order_urgent": True, "classification": "REGULAR"},
    ]) == (60, "URGENT")
    custom = ReplenishmentPolicyV5(proposal_ttl_minutes=120, urgent_proposal_ttl_minutes=30)
    assert custom.ttl_for_lines([{"order_urgent": True}]) == (30, "URGENT")


def test_v5_demand_valid_until_uses_staging_time_and_ttl():
    policy = ReplenishmentPolicyV5()
    staged = datetime(2026, 12, 31, 10, 0, 0)
    assert policy.demand_valid_until(staged, [{"order_urgent": False}]) == staged + timedelta(minutes=240)
    assert policy.demand_valid_until(staged, [{"order_urgent": True}]) == staged + timedelta(minutes=60)
    aware = datetime(2026, 12, 31, 10, 0, 0, tzinfo=__import__("datetime").timezone.utc)
    assert policy.demand_valid_until(aware, [{"order_urgent": False}]) == datetime(2026, 12, 31, 14, 0, 0)


def test_v5_rejects_non_positive_ttl():
    with pytest.raises(AppError):
        ReplenishmentPolicyV5(proposal_ttl_minutes=0)
    with pytest.raises(AppError):
        ReplenishmentPolicyV5(urgent_proposal_ttl_minutes=-1)


def test_validity_helper_keeps_non_replenishment_legacy_and_flags_replenishment_demand_expiry():
    from app.execution.validity import derive_validity_fields

    now = datetime(2026, 12, 31, 12, 0, 0)
    legacy = derive_validity_fields(
        action="refund", change_status="EXPIRED", gate_status="PENDING",
        expires_at=now - timedelta(hours=1), demand_valid_until=now - timedelta(hours=1),
        blocked_reason=None, now=now,
    )
    assert legacy["validity_state"] == "VALID"
    assert legacy["expired_reason"] is None
    assert legacy["replan_available"] is False
    assert legacy["demand_valid_until"] is None

    expired = derive_validity_fields(
        action="replenishment", change_status="PENDING_GATE", gate_status="PENDING",
        expires_at=now + timedelta(hours=12), demand_valid_until=now - timedelta(minutes=1),
        blocked_reason=None, now=now,
    )
    assert expired["validity_state"] == "EXPIRED"
    assert expired["expired_reason"] == "PROPOSAL_EXPIRED"
    assert expired["replan_available"] is True
    assert expired["effective_deadline"] == (now - timedelta(minutes=1)).isoformat()

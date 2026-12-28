# -*- coding: utf-8 -*-
from __future__ import annotations

import pytest

from app.domain.enums import (
    AGENT_ROLE_NAMES,
    AgentRole,
    Domain,
    ExecutionAgentRole,
    PlatformRole,
    WriteAction,
)
from app.domain.errors import AppError, ErrorCode
from app.domain.ids import (
    is_valid_env_id,
    is_valid_tenant_id,
    is_valid_user_id,
)


def test_platform_roles_are_exact_nine():
    assert [r.value for r in PlatformRole] == [
        "ADMIN",
        "INTEGRATOR",
        "ANALYST",
        "BUYER",
        "SUPPORT",
        "FINANCE",
        "MANAGER",
        "EXECUTOR",
        "AUDITOR",
    ]
    assert len(PlatformRole) == 9


def test_agent_roles_are_a01_to_a08_e01_x01():
    assert [r.value for r in AgentRole] == [
        "A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "E01", "X01",
    ]
    assert AGENT_ROLE_NAMES[AgentRole.A01] == "COORDINATOR"
    assert AGENT_ROLE_NAMES[AgentRole.A02] == "EVIDENCE"
    assert AGENT_ROLE_NAMES[AgentRole.A03] == "REPLENISHMENT"
    assert AGENT_ROLE_NAMES[AgentRole.A04] == "FULFILLMENT"
    assert AGENT_ROLE_NAMES[AgentRole.A05] == "VOC"
    assert AGENT_ROLE_NAMES[AgentRole.A06] == "CONTRIBUTION"
    assert AGENT_ROLE_NAMES[AgentRole.A07] == "SYNTHESIS"
    assert AGENT_ROLE_NAMES[AgentRole.A08] == "REVIEW"
    assert AGENT_ROLE_NAMES[AgentRole.E01] == "AFTERSALES"
    assert AGENT_ROLE_NAMES[AgentRole.X01] == "EXECUTOR"


def test_execution_roles_and_write_actions():
    assert {r.value for r in ExecutionAgentRole} == {
        "coordinator", "supply_specialist", "aftersales_specialist", "executor", "reviewer",
    }
    assert {a.value for a in WriteAction} == {
        "create_purchase_order_draft",
        "create_shipping_order",
        "create_internal_ticket",
        "refund",
        "address_change",
    }
    assert {d.value for d in Domain} == {"supply", "aftersales", "crm"}


def test_id_validators():
    assert is_valid_tenant_id("TNT-000001")
    assert not is_valid_tenant_id("TNT-1")
    assert not is_valid_tenant_id("tenant-000001")
    assert is_valid_env_id("ENV-000001")
    assert not is_valid_env_id("ENV-1")
    assert is_valid_user_id("U-2001")
    assert is_valid_user_id("A-01")
    assert not is_valid_user_id("U-20")
    assert not is_valid_user_id("admin")


def test_app_error_carries_stable_code():
    err = AppError(ErrorCode.FORBIDDEN, "denied")
    assert err.code is ErrorCode.FORBIDDEN
    assert str(err) == "FORBIDDEN: denied"
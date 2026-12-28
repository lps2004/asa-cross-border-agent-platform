# -*- coding: utf-8 -*-
"""v0.3 role / domain / write-action enums (docs/02 §1, docs/03 §7, docs/04 §13)."""
from __future__ import annotations

from enum import StrEnum


class PlatformRole(StrEnum):
    ADMIN = "ADMIN"
    INTEGRATOR = "INTEGRATOR"
    ANALYST = "ANALYST"
    BUYER = "BUYER"
    SUPPORT = "SUPPORT"
    FINANCE = "FINANCE"
    MANAGER = "MANAGER"
    EXECUTOR = "EXECUTOR"
    AUDITOR = "AUDITOR"


class AgentRole(StrEnum):
    A01 = "A01"
    A02 = "A02"
    A03 = "A03"
    A04 = "A04"
    A05 = "A05"
    A06 = "A06"
    A07 = "A07"
    A08 = "A08"
    E01 = "E01"
    X01 = "X01"


AGENT_ROLE_NAMES: dict[AgentRole, str] = {
    AgentRole.A01: "COORDINATOR",
    AgentRole.A02: "EVIDENCE",
    AgentRole.A03: "REPLENISHMENT",
    AgentRole.A04: "FULFILLMENT",
    AgentRole.A05: "VOC",
    AgentRole.A06: "CONTRIBUTION",
    AgentRole.A07: "SYNTHESIS",
    AgentRole.A08: "REVIEW",
    AgentRole.E01: "AFTERSALES",
    AgentRole.X01: "EXECUTOR",
}


class ExecutionAgentRole(StrEnum):
    """Execution-domain agent_role values stored in asa_control.agent_runs."""

    COORDINATOR = "coordinator"
    SUPPLY_SPECIALIST = "supply_specialist"
    AFTERSALES_SPECIALIST = "aftersales_specialist"
    EXECUTOR = "executor"
    REVIEWER = "reviewer"


class Domain(StrEnum):
    SUPPLY = "supply"
    AFTERSALES = "aftersales"
    CRM = "crm"


class WriteAction(StrEnum):
    """The only five controlled write actions allowed in v0.3."""

    CREATE_PURCHASE_ORDER_DRAFT = "create_purchase_order_draft"
    CREATE_SHIPPING_ORDER = "create_shipping_order"
    CREATE_INTERNAL_TICKET = "create_internal_ticket"
    REFUND = "refund"
    ADDRESS_CHANGE = "address_change"


class ConnectorKind(StrEnum):
    """Six connector families from docs/03 §3.1; FINANCE/CHANNEL are M1 placeholders."""

    ERP = "ERP"
    OMS = "OMS"
    WMS = "WMS"
    CRM = "CRM"
    FINANCE = "FINANCE"
    CHANNEL = "CHANNEL"
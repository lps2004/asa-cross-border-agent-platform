# -*- coding: utf-8 -*-
"""Replenishment demand validity rules (SP-2027-04-v5) — pure deterministic code.

v5 inherits v4's forecast / ETA batches / stock buckets / quality blocking math
without changing it.  Its only new behavior is the demand validity window that
starts when a replenishment change is staged and bounds how long that frozen
demand may still be approved or executed.  v1–v4 stay frozen.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from app.domain.errors import AppError, ErrorCode
from app.rules.replenishment_v4 import ReplenishmentPolicyV4

V5_POLICY_VERSION = "SP-2027-04-v5"
DEFAULT_PROPOSAL_TTL_MINUTES = 240
DEFAULT_URGENT_PROPOSAL_TTL_MINUTES = 60


@dataclass(frozen=True)
class ReplenishmentPolicyV5(ReplenishmentPolicyV4):
    version: str = V5_POLICY_VERSION
    proposal_ttl_minutes: int = DEFAULT_PROPOSAL_TTL_MINUTES
    urgent_proposal_ttl_minutes: int = DEFAULT_URGENT_PROPOSAL_TTL_MINUTES

    def __post_init__(self) -> None:
        if int(self.proposal_ttl_minutes) <= 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "proposal_ttl_minutes must be positive")
        if int(self.urgent_proposal_ttl_minutes) <= 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "urgent_proposal_ttl_minutes must be positive")

    @classmethod
    def from_v4(
        cls,
        base: ReplenishmentPolicyV4,
        *,
        proposal_ttl_minutes: int | None = None,
        urgent_proposal_ttl_minutes: int | None = None,
    ) -> "ReplenishmentPolicyV5":
        """Copy v4 calculation knobs; override only v5 validity parameters."""
        data = {f.name: getattr(base, f.name) for f in fields(ReplenishmentPolicyV4)}
        data["version"] = V5_POLICY_VERSION
        data["proposal_ttl_minutes"] = (
            proposal_ttl_minutes if proposal_ttl_minutes is not None else DEFAULT_PROPOSAL_TTL_MINUTES
        )
        data["urgent_proposal_ttl_minutes"] = (
            urgent_proposal_ttl_minutes
            if urgent_proposal_ttl_minutes is not None
            else DEFAULT_URGENT_PROPOSAL_TTL_MINUTES
        )
        return cls(**data)

    @classmethod
    def from_supply_policy(cls, base: Any) -> "ReplenishmentPolicyV5":
        return cls.from_v4(ReplenishmentPolicyV4.from_supply_policy(base))

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data.update({
            "version": self.version,
            "proposal_ttl_minutes": int(self.proposal_ttl_minutes),
            "urgent_proposal_ttl_minutes": int(self.urgent_proposal_ttl_minutes),
        })
        return data

    def ttl_for_lines(self, lines: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
        """Return (ttl_minutes, reason) for a proposal; any urgent line uses urgent TTL."""
        line_list = list(lines)
        for line in line_list:
            urgent = line.get("order_urgent")
            late = line.get("arrival_after_stockout")
            if urgent is True or late is True:
                return int(self.urgent_proposal_ttl_minutes), "URGENT"
            if urgent is None and late is None and str(line.get("classification") or "") == "STOCKOUT_RISK":
                # Legacy v1 stage suggestions do not expose latest_order_date flags.
                return int(self.urgent_proposal_ttl_minutes), "URGENT"
        return int(self.proposal_ttl_minutes), "STANDARD"

    def demand_valid_until(self, staged_at: datetime, lines: Iterable[Mapping[str, Any]]) -> datetime:
        ttl, _ = self.ttl_for_lines(lines)
        if staged_at.tzinfo is not None:
            staged_at = staged_at.replace(tzinfo=None)
        return staged_at + timedelta(minutes=ttl)

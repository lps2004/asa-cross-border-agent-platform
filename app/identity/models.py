# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass

from app.domain.enums import PlatformRole


@dataclass(frozen=True)
class Grant:
    """One user_grants row. NULL dimension = unrestricted inside the tenant."""

    role: PlatformRole
    shop_id: str | None = None
    warehouse_id: str | None = None
    customer_id: str | None = None

    def matches(
        self,
        *,
        shop_id: str | None = None,
        warehouse_id: str | None = None,
        customer_id: str | None = None,
    ) -> bool:
        for target, allowed in (
            (shop_id, self.shop_id),
            (warehouse_id, self.warehouse_id),
            (customer_id, self.customer_id),
        ):
            if target is not None and allowed is not None and target != allowed:
                return False
        return True


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str
    display_name: str
    grants: tuple[Grant, ...] = ()

    def grants_for(self, role: PlatformRole | str) -> tuple[Grant, ...]:
        wanted = PlatformRole(role)
        return tuple(g for g in self.grants if g.role is wanted)

    def has_role(self, role: PlatformRole | str) -> bool:
        return bool(self.grants_for(role))
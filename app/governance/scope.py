# -*- coding: utf-8 -*-
"""Scope context and fail-closed scope checks shared by M5 services."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode


def _norm(values: Iterable[str] | None) -> tuple[str, ...] | None:
    if values is None:
        return None
    return tuple(sorted({str(v) for v in values if str(v).strip()}))


@dataclass(frozen=True)
class ScopeContext:
    tenant_id: str
    env_id: str
    role_code: str | None = None
    user_id: str | None = None
    shop_id: str | None = None
    warehouse_id: str | None = None
    customer_id: str | None = None
    allowed_shops: tuple[str, ...] | None = None
    allowed_warehouses: tuple[str, ...] | None = None
    allowed_customers: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "tenant_id is required")
        if not isinstance(self.env_id, str) or not self.env_id.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "env_id is required")
        object.__setattr__(self, "allowed_shops", _norm(self.allowed_shops))
        object.__setattr__(self, "allowed_warehouses", _norm(self.allowed_warehouses))
        object.__setattr__(self, "allowed_customers", _norm(self.allowed_customers))

    @property
    def scope_key(self) -> tuple[Any, ...]:
        return (
            self.tenant_id, self.env_id, self.role_code or "",
            self.shop_id or "", self.warehouse_id or "", self.customer_id or "",
            self.allowed_shops, self.allowed_warehouses, self.allowed_customers,
        )

    def allows(
        self,
        *,
        shop_id: str | None = None,
        warehouse_id: str | None = None,
        customer_id: str | None = None,
    ) -> bool:
        for target, selected, allowed in (
            (shop_id, self.shop_id, self.allowed_shops),
            (warehouse_id, self.warehouse_id, self.allowed_warehouses),
            (customer_id, self.customer_id, self.allowed_customers),
        ):
            if target is not None and allowed is not None and target not in allowed:
                return False
            if target is not None and selected is not None and target != selected:
                return False
        return True

    def db_filters(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "env_id": self.env_id,
            "shop_id": self.shop_id,
            "warehouse_id": self.warehouse_id,
            "customer_id": self.customer_id,
        }


def require_scope(
    scope: ScopeContext,
    *,
    tenant_id: str | None = None,
    env_id: str | None = None,
    shop_id: str | None = None,
    warehouse_id: str | None = None,
    customer_id: str | None = None,
) -> ScopeContext:
    """Reject cross-tenant/env with a uniform NOT_FOUND; reject dimension escalation."""
    if tenant_id is not None and tenant_id != scope.tenant_id:
        raise AppError(ErrorCode.NOT_FOUND, "resource not found")
    if env_id is not None and env_id != scope.env_id:
        raise AppError(ErrorCode.NOT_FOUND, "resource not found")
    if not scope.allows(shop_id=shop_id, warehouse_id=warehouse_id, customer_id=customer_id):
        raise AppError(ErrorCode.FORBIDDEN, "access denied")
    return scope


def filter_by_scope(
    rows: Iterable[dict[str, Any]],
    scope: ScopeContext,
    *,
    tenant_key: str = "tenant_id",
    env_key: str = "env_id",
    shop_key: str = "shop_id",
    warehouse_key: str = "warehouse_id",
    customer_key: str = "customer_id",
) -> list[dict[str, Any]]:
    """Filter rows with tenant/env first, then optional dimension fields."""
    result: list[dict[str, Any]] = []
    for row in rows:
        if tenant_key in row and row[tenant_key] != scope.tenant_id:
            continue
        if env_key in row and row[env_key] != scope.env_id:
            continue
        if shop_key in row and not scope.allows(shop_id=row[shop_key]):
            continue
        if warehouse_key in row and not scope.allows(warehouse_id=row[warehouse_key]):
            continue
        if customer_key in row and not scope.allows(customer_id=row[customer_key]):
            continue
        result.append(row)
    return result
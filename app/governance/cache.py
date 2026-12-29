# -*- coding: utf-8 -*-
"""Tenant/env/role/scope namespaced in-memory cache (M5 governance primitive)."""
from __future__ import annotations

from typing import Any

from app.governance.scope import ScopeContext, require_scope


class ScopedCache:
    def __init__(self) -> None:
        self._store: dict[tuple[Any, ...], Any] = {}

    @staticmethod
    def namespace(
        scope: ScopeContext,
        key: str,
        *,
        shop_id: str | None = None,
        warehouse_id: str | None = None,
        customer_id: str | None = None,
    ) -> tuple[Any, ...]:
        require_scope(scope, shop_id=shop_id, warehouse_id=warehouse_id, customer_id=customer_id)
        effective_shop = shop_id if shop_id is not None else scope.shop_id
        effective_wh = warehouse_id if warehouse_id is not None else scope.warehouse_id
        effective_cust = customer_id if customer_id is not None else scope.customer_id
        return (
            scope.tenant_id, scope.env_id, scope.role_code or "",
            effective_shop or "", effective_wh or "", effective_cust or "",
            scope.allowed_shops, scope.allowed_warehouses, scope.allowed_customers,
            str(key),
        )

    def get(self, scope: ScopeContext, key: str, default: Any = None, **dims: Any) -> Any:
        return self._store.get(self.namespace(scope, key, **dims), default)

    def set(self, scope: ScopeContext, key: str, value: Any, **dims: Any) -> None:
        self._store[self.namespace(scope, key, **dims)] = value

    def delete(self, scope: ScopeContext, key: str, **dims: Any) -> None:
        self._store.pop(self.namespace(scope, key, **dims), None)

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)
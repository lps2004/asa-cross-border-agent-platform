# -*- coding: utf-8 -*-
"""Minimal identity / platform-role / data-scope service (M0-T2).

Tenant isolation: a principal always belongs to one tenant, and authorization
against any other tenant id is denied. Platform roles are exact grants (ADMIN
does not implicitly gain MANAGER/EXECUTOR/BUYER rights). Scope dimensions
(shop / warehouse / customer) are checked independently; a NULL grant value
means unrestricted inside the tenant.
"""
from __future__ import annotations

import pymysql

from app.domain.enums import PlatformRole
from app.domain.errors import AppError, ErrorCode
from app.domain.ids import is_valid_tenant_id, is_valid_user_id
from app.identity.models import Grant, Principal
from scripts import _env


class IdentityService:
    def __init__(self, database: str | None = None) -> None:
        self.database = database

    def _connect(self):
        _env.load_env()
        root_cfg = _env.mysql_root_config()
        intel_cfg = _env.schema_topology()["intel"]
        return pymysql.connect(
            host=root_cfg["host"],
            port=root_cfg["port"],
            user=intel_cfg["user"],
            password=intel_cfg["password"],
            database=self.database or intel_cfg["name"],
            charset="utf8mb4",
            autocommit=True,
            connect_timeout=5,
        )

    def load_principal(self, tenant_id: str, user_id: str) -> Principal | None:
        if not is_valid_tenant_id(tenant_id) or not is_valid_user_id(user_id):
            return None
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT u.user_id, u.tenant_id, u.display_name, "
                    "       g.role_code, g.shop_id, g.warehouse_id, g.customer_id "
                    "FROM users u "
                    "LEFT JOIN user_grants g "
                    "  ON g.user_id = u.user_id AND g.tenant_id = u.tenant_id "
                    "WHERE u.tenant_id = %s AND u.user_id = %s AND u.status = 'ACTIVE' "
                    "ORDER BY g.role_code, g.grant_id",
                    (tenant_id, user_id),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        if not rows:
            return None
        first = rows[0]
        grants = tuple(
            Grant(
                role=PlatformRole(row[3]),
                shop_id=row[4],
                warehouse_id=row[5],
                customer_id=row[6],
            )
            for row in rows
            if row[3] is not None
        )
        return Principal(
            user_id=first[0],
            tenant_id=first[1],
            display_name=first[2],
            grants=grants,
        )

    def can(
        self,
        principal: Principal | None,
        role: PlatformRole | str,
        *,
        tenant_id: str | None = None,
        shop_id: str | None = None,
        warehouse_id: str | None = None,
        customer_id: str | None = None,
    ) -> bool:
        if principal is None:
            return False
        wanted = PlatformRole(role)
        if tenant_id is not None and tenant_id != principal.tenant_id:
            return False
        grants = principal.grants_for(wanted)
        if not grants:
            return False
        if shop_id is None and warehouse_id is None and customer_id is None:
            return True
        return any(
            g.matches(shop_id=shop_id, warehouse_id=warehouse_id, customer_id=customer_id)
            for g in grants
        )

    def require(
        self,
        principal: Principal | None,
        role: PlatformRole | str,
        *,
        tenant_id: str | None = None,
        shop_id: str | None = None,
        warehouse_id: str | None = None,
        customer_id: str | None = None,
    ) -> None:
        if not self.can(
            principal,
            role,
            tenant_id=tenant_id,
            shop_id=shop_id,
            warehouse_id=warehouse_id,
            customer_id=customer_id,
        ):
            raise AppError(ErrorCode.FORBIDDEN, "access denied")
# -*- coding: utf-8 -*-
"""UAT-32: memory/preference isolation, 90-day cap, permission-change invalidation, revoke/cache, model read-only, resume gaps."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain.errors import AppError, ErrorCode
from app.memory import MemoryService
from tests.conftest import connect_root

T1, E1, U1 = "TNT-000001", "ENV-000001", "U-2001"
T2, E2, U2 = "TNT-000002", "ENV-000003", "U-3001"


def _confirm_preference(svc: MemoryService, *, tenant_id: str, env_id: str, user_id: str,
                        content: dict) -> dict:
    draft = svc.propose_preference(
        tenant_id=tenant_id, env_id=env_id, user_id=user_id, content=content,
    )
    return svc.confirm_preference(
        draft["memory_id"], tenant_id=tenant_id, env_id=env_id, user_id=user_id,
        confirmed_by=user_id, trace_id=f"trc-uat32-{user_id}",
    )


def test_preferences_are_tenant_user_isolated_and_ttl_is_capped_at_90_days(m3_db):
    svc = MemoryService(database=m3_db)
    pref1 = _confirm_preference(svc, tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "compact"})
    pref2 = _confirm_preference(svc, tenant_id=T2, env_id=E2, user_id=U2, content={"theme": "compact"})
    assert pref1["memory_id"] != pref2["memory_id"]
    assert pref1["content_json"]["theme"] == pref2["content_json"]["theme"] == "compact"
    ids1 = {m["memory_id"] for m in svc.list_effective(
        tenant_id=T1, env_id=E1, user_id=U1, scope_kind="PREFERENCE")}
    ids2 = {m["memory_id"] for m in svc.list_effective(
        tenant_id=T2, env_id=E2, user_id=U2, scope_kind="PREFERENCE")}
    assert ids1 == {pref1["memory_id"]}
    assert ids2 == {pref2["memory_id"]}
    # cross-tenant/env/user read denied and no leak in list
    for kwargs in (
        dict(tenant_id=T2, env_id=E2, user_id=U2),
        dict(tenant_id=T1, env_id="ENV-000002", user_id=U1),
        dict(tenant_id=T1, env_id=E1, user_id="U-2002"),
    ):
        with pytest.raises(AppError) as exc:
            svc.get(pref1["memory_id"], **kwargs)
        assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND
    assert svc.list_effective(tenant_id=T2, env_id=E2, user_id=U1, scope_kind="PREFERENCE") == []

    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    # No explicit expiry defaults to <=90 days (never permanent for preferences).
    default_pref = svc.propose_preference(
        tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "light"},
    )
    assert default_pref["expires_at"] is not None
    delta = default_pref["expires_at"] - now
    assert timedelta(days=89) < delta <= timedelta(days=90, seconds=30)
    # 90 days exactly allowed; >90 days rejected.
    at_cap = svc.propose_preference(
        tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "nord"},
        expires_at=now + timedelta(days=90),
    )
    assert at_cap["expires_at"] is not None
    with pytest.raises(AppError) as exc:
        svc.propose_preference(
            tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "forever"},
            expires_at=now + timedelta(days=91),
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    assert "90" in exc.value.message


def test_permission_change_invalidates_and_revoke_invalidates_cache(m3_db):
    svc = MemoryService(database=m3_db)
    pref = _confirm_preference(svc, tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "compact"})
    effective = svc.list_effective(tenant_id=T1, env_id=E1, user_id=U1, scope_kind="PREFERENCE")
    assert [m["memory_id"] for m in effective] == [pref["memory_id"]]
    # Read path populated cache for this fingerprint.
    assert len(svc._effective_cache) >= 1
    cached = svc.list_effective(tenant_id=T1, env_id=E1, user_id=U1, scope_kind="PREFERENCE")
    assert [m["memory_id"] for m in cached] == [pref["memory_id"]]

    conn = connect_root(m3_db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO user_grants (grant_id, tenant_id, user_id, role_code, shop_id, "
                "warehouse_id, customer_id, granted_at) VALUES (%s,%s,%s,%s,NULL,NULL,NULL,%s)",
                ("GR-UAT32-TMP", T1, U1, "ANALYST", datetime.now(timezone.utc).replace(tzinfo=None)),
            )
    finally:
        conn.close()
    try:
        after_grant = svc.list_effective(tenant_id=T1, env_id=E1, user_id=U1, scope_kind="PREFERENCE")
        assert after_grant == []
    finally:
        conn = connect_root(m3_db)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_grants WHERE grant_id=%s", ("GR-UAT32-TMP",))
        finally:
            conn.close()
    # Grant restored -> fingerprint matches again; revoke must invalidate both DB and cache.
    assert [m["memory_id"] for m in svc.list_effective(
        tenant_id=T1, env_id=E1, user_id=U1, scope_kind="PREFERENCE")] == [pref["memory_id"]]
    revoked = svc.revoke(pref["memory_id"], tenant_id=T1, env_id=E1, user_id=U1, trace_id="trc-uat32-revoke")
    assert revoked["revoked_at"] is not None
    assert svc.list_effective(tenant_id=T1, env_id=E1, user_id=U1, scope_kind="PREFERENCE") == []


def test_model_is_read_only_and_resume_skips_fulfilled_gaps(m3_db):
    svc = MemoryService(database=m3_db)
    with pytest.raises(AppError) as exc:
        svc.remember_task(
            tenant_id=T1, env_id=E1, user_id=U1, content={"note": "x"}, actor_type="model",
        )
    assert exc.value.code == ErrorCode.FORBIDDEN
    with pytest.raises(AppError) as exc:
        svc.propose_preference(
            tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "dark"}, actor_type="model",
        )
    assert exc.value.code == ErrorCode.FORBIDDEN
    pref = _confirm_preference(svc, tenant_id=T1, env_id=E1, user_id=U1, content={"theme": "light"})
    with pytest.raises(AppError) as exc:
        svc.confirm_preference(
            pref["memory_id"], tenant_id=T1, env_id=E1, user_id=U1,
            confirmed_by=U1, actor_type="model",
        )
    assert exc.value.code == ErrorCode.FORBIDDEN

    task = svc.remember_task(
        tenant_id=T1, env_id=E1, user_id=U1,
        content={"resume_key": "resume-a", "fulfilled_gaps": ["GAP_A", "GAP_C"]},
    )
    assert task["scope_kind"] == "TASK"
    pending = svc.pending_gaps(
        tenant_id=T1, env_id=E1, user_id=U1,
        gaps=["GAP_A", "GAP_B", "GAP_C", "GAP_D"], task_key="resume-a",
    )
    assert pending == ["GAP_B", "GAP_D"]
    # Another resumed task cannot inherit this task's fulfilled gaps.
    other = svc.pending_gaps(
        tenant_id=T1, env_id=E1, user_id=U1,
        gaps=["GAP_A", "GAP_B"], task_key="resume-b",
    )
    assert other == ["GAP_A", "GAP_B"]
    # Task memory is user-scoped too.
    assert svc.pending_gaps(
        tenant_id=T2, env_id=E2, user_id=U2,
        gaps=["GAP_A", "GAP_B"], task_key="resume-a",
    ) == ["GAP_A", "GAP_B"]
# -*- coding: utf-8 -*-
"""M6 integration: TASK vs PREFERENCE memory, confirmation, expiry/revoke and isolation."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain.errors import AppError, ErrorCode
from app.memory import MemoryService

TENANT, ENV, USER = "TNT-000001", "ENV-000001", "U-2001"


def test_task_memory_and_preference_confirmation_are_separated(m3_db):
    svc = MemoryService(database=m3_db)
    task = svc.remember_task(
        tenant_id=TENANT, env_id=ENV, user_id=USER,
        content={"last_scene": "FULFILLMENT", "warehouse_id": "WH-US-01"},
    )
    assert task["scope_kind"] == "TASK"
    # unconfirmed preference is stored as draft but never effective
    draft = svc.propose_preference(
        tenant_id=TENANT, env_id=ENV, user_id=USER, content={"theme": "compact", "language": "zh-CN"},
    )
    assert draft["scope_kind"] == "PREFERENCE" and draft["content_json"]["confirmed"] is False
    effective = svc.list_effective(tenant_id=TENANT, env_id=ENV, user_id=USER)
    assert [m["memory_id"] for m in effective] == [task["memory_id"]]
    assert svc.list_effective(tenant_id=TENANT, env_id=ENV, user_id=USER, scope_kind="PREFERENCE") == []

    confirmed = svc.confirm_preference(
        draft["memory_id"], tenant_id=TENANT, env_id=ENV, user_id=USER,
        confirmed_by=USER, trace_id="trc-mem-confirm-1",
    )
    assert confirmed["content_json"]["confirmed"] is True
    prefs = svc.list_effective(tenant_id=TENANT, env_id=ENV, user_id=USER, scope_kind="PREFERENCE")
    assert [p["memory_id"] for p in prefs] == [draft["memory_id"]]
    # only owner can confirm
    other = svc.propose_preference(
        tenant_id=TENANT, env_id=ENV, user_id=USER, content={"theme": "dark"},
    )
    with pytest.raises(AppError) as exc:
        svc.confirm_preference(other["memory_id"], tenant_id=TENANT, env_id=ENV, user_id=USER,
                               confirmed_by="U-2002")
    assert exc.value.code == ErrorCode.FORBIDDEN


def test_expiry_and_revocation_invalidate_immediately_and_scope_isolation(m3_db):
    svc = MemoryService(database=m3_db)
    past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=2)
    expired = svc.remember_task(tenant_id=TENANT, env_id=ENV, user_id=USER,
                                content={"note": "old"}, expires_at=past)
    active = svc.remember_task(tenant_id=TENANT, env_id=ENV, user_id=USER,
                               content={"note": "fresh"}, expires_at=future)
    pref = svc.propose_preference(tenant_id=TENANT, env_id=ENV, user_id=USER,
                                  content={"theme": "light"})
    svc.confirm_preference(pref["memory_id"], tenant_id=TENANT, env_id=ENV, user_id=USER,
                           confirmed_by=USER)
    ids = {m["memory_id"] for m in svc.list_effective(tenant_id=TENANT, env_id=ENV, user_id=USER)}
    assert active["memory_id"] in ids and pref["memory_id"] in ids
    assert expired["memory_id"] not in ids

    svc.revoke(pref["memory_id"], tenant_id=TENANT, env_id=ENV, user_id=USER, trace_id="trc-mem-revoke-1")
    ids_after = {m["memory_id"] for m in svc.list_effective(tenant_id=TENANT, env_id=ENV, user_id=USER)}
    assert pref["memory_id"] not in ids_after and active["memory_id"] in ids_after
    # cross-user / cross-tenant / cross-env read denied
    for kwargs in (
        dict(tenant_id=TENANT, env_id=ENV, user_id="U-2002"),
        dict(tenant_id="TNT-000002", env_id=ENV, user_id=USER),
        dict(tenant_id=TENANT, env_id="ENV-000002", user_id=USER),
    ):
        with pytest.raises(AppError) as exc:
            svc.get(active["memory_id"], **kwargs)
        assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND
    assert svc.list_effective(tenant_id=TENANT, env_id=ENV, user_id="U-2002") == []


def test_model_cannot_write_memory_and_sensitive_permanent_preference_forbidden(m3_db):
    svc = MemoryService(database=m3_db)
    with pytest.raises(AppError) as exc:
        svc.remember_task(tenant_id=TENANT, env_id=ENV, user_id=USER, content={"x": 1}, actor_type="model")
    assert exc.value.code == ErrorCode.FORBIDDEN
    with pytest.raises(AppError) as exc:
        svc.propose_preference(tenant_id=TENANT, env_id=ENV, user_id=USER,
                               content={"x": 1}, actor_type="model")
    assert exc.value.code == ErrorCode.FORBIDDEN
    # sensitive business data cannot become permanent preference; temporary version is allowed & redacted in audit
    with pytest.raises(AppError) as exc:
        svc.propose_preference(
            tenant_id=TENANT, env_id=ENV, user_id=USER,
            content={"inventory_note": "SKU-1001 stock=12", "confirmed": True},
        )
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
    temp = svc.propose_preference(
        tenant_id=TENANT, env_id=ENV, user_id=USER,
        content={"buyer_email": "buyer@example.com"}, expires_at=future,
        trace_id="trc-mem-sensitive-1",
    )
    assert temp["scope_kind"] == "PREFERENCE"
    # audit detail must not contain raw email
    from app.infrastructure.db import business_connect
    conn = business_connect("intel", m3_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT detail_json FROM audit_log WHERE action='memory_preference_propose' "
                        "AND trace_id=%s", ("trc-mem-sensitive-1",))
            detail = cur.fetchone()["detail_json"]
    finally:
        conn.close()
    text = detail if isinstance(detail, str) else str(detail)
    assert "buyer@example.com" not in text
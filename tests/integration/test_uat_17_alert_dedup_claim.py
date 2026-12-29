# -*- coding: utf-8 -*-
"""UAT-17: repeated analysis on same object/window updates one alert; claim != resolve; close never mutates source."""
from __future__ import annotations

import uuid

from app.decisions.alerts import AlertService
from app.decisions.proposals import ProposalService
from app.infrastructure.db import business_connect

TENANT, ENV = "TNT-000001", "ENV-000001"
TRACE = "trc-uat17-" + uuid.uuid4().hex[:10]


def _count(db: str, sql: str, params=()) -> int:
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()["n"])
    finally:
        conn.close()


def test_uat_17_alert_dedup_claim_and_close_does_not_mutate_source(m3_db):
    db = m3_db
    alerts = AlertService(database=db)
    kwargs = dict(
        tenant_id=TENANT, env_id=ENV, scene="FULFILLMENT", object_type="ORDER",
        object_id="SO-UAT17-0001", window_key="2026-12-28", rule_version="M6-FULFILLMENT-v1",
        trace_id=TRACE,
    )
    first, created1 = alerts.raise_alert(**kwargs)
    second, created2 = alerts.raise_alert(**kwargs)
    assert created1 is True and created2 is False
    assert first["alert_id"] == second["alert_id"] and first["dedup_key"] == second["dedup_key"]
    assert _count(db, "SELECT COUNT(*) n FROM alerts WHERE dedup_key=%s", (first["dedup_key"],)) == 1
    # raising again for a different object/window is a new alert row
    other, created3 = alerts.raise_alert(**dict(kwargs, object_id="SO-UAT17-0002"))
    assert created3 is True and other["alert_id"] != first["alert_id"]

    # source proposal row must remain byte-for-byte unchanged when alert is claimed/closed
    proposals = ProposalService(database=db)
    proposal = proposals.create_candidate_comparison(
        tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001",
        candidates=[
            {"hypothesis": "补货", "alternative": "空运 10 件", "cost_cents": 1200, "risk": "低",
             "non_executable_reason": None, "evidence_refs": ["snapshot:SNP-000001:supply"]},
            {"hypothesis": "不补货", "alternative": "观察", "cost_cents": 0, "risk": "高",
             "non_executable_reason": "无供应商报价", "evidence_refs": ["metric:replenishment_v1"]},
        ], trace_id=TRACE,
    )
    before = (proposal["proposal_id"], proposal["version"], proposal["payload_hash"],
              proposal["status"], proposal["params_json"])

    claimed = alerts.claim(first["alert_id"], tenant_id=TENANT, env_id=ENV,
                           claimed_by="U-2001", trace_id=TRACE)
    assert claimed["status"] == "CLAIMED" and claimed["claimed_by"] == "U-2001"
    assert claimed["closed_at"] is None  # claim is not resolution
    # idempotent same claim; different claimer rejected
    assert alerts.claim(first["alert_id"], tenant_id=TENANT, env_id=ENV,
                        claimed_by="U-2001", trace_id=TRACE)["status"] == "CLAIMED"
    from app.domain.errors import AppError, ErrorCode
    try:
        alerts.claim(first["alert_id"], tenant_id=TENANT, env_id=ENV, claimed_by="U-2002")
        raise AssertionError("expected FORBIDDEN")
    except AppError as exc:
        assert exc.code == ErrorCode.FORBIDDEN

    closed = alerts.close(first["alert_id"], tenant_id=TENANT, env_id=ENV, actor="U-2001", trace_id=TRACE)
    assert closed["status"] == "CLOSED" and closed["closed_at"] is not None
    after = proposals.get(proposal["proposal_id"], tenant_id=TENANT, env_id=ENV)
    assert (after["proposal_id"], after["version"], after["payload_hash"],
            after["status"], after["params_json"]) == before

    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT action, detail_json, trace_id FROM audit_log WHERE trace_id=%s", (TRACE,))
            rows = list(cur.fetchall())
    finally:
        conn.close()
    actions = {r["action"] for r in rows}
    assert {"alert_raise", "alert_claim", "alert_close"} <= actions
    assert all(r["trace_id"] == TRACE for r in rows)
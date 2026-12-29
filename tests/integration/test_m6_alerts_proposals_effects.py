# -*- coding: utf-8 -*-
"""M6 integration: alert dedup, candidate proposal versioning and effect record lifecycle."""
from __future__ import annotations

import uuid

import pytest

from app.decisions.alerts import AlertService, alert_dedup_key
from app.decisions.proposals import ProposalService
from app.domain.errors import AppError, ErrorCode
from app.execution.effects import EffectRecordService

TENANT, ENV = "TNT-000001", "ENV-000001"


def test_alert_dedup_key_is_scope_sensitive():
    base = dict(tenant_id=TENANT, env_id=ENV, scene="VOC", object_type="ORDER",
                object_id="SO-1", window_key="2026-12-28", rule_version="v1")
    assert alert_dedup_key(**base) == alert_dedup_key(**base)
    assert alert_dedup_key(**base) != alert_dedup_key(**dict(base, tenant_id="TNT-000002"))
    assert alert_dedup_key(**base) != alert_dedup_key(**dict(base, window_key="2026-12-29"))


def test_candidate_comparison_same_snapshot_versioning_and_cross_snapshot_rejected(m3_db):
    svc = ProposalService(database=m3_db)
    candidates = [
        {"hypothesis": "补货 20 件", "alternative": "空运", "cost_cents": 1000, "risk": "中",
         "non_executable_reason": None, "evidence_refs": ["snapshot:SNP-000001:supply"]},
        {"hypothesis": "补货 10 件", "alternative": "海运", "cost_cents": 300, "risk": "低",
         "non_executable_reason": "船期超过窗口", "evidence_refs": ["metric:replenishment_v1"]},
    ]
    p = svc.create_candidate_comparison(
        tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001", candidates=candidates,
    )
    assert p["version"] == 1 and p["status"] == "DRAFT" and p["snapshot_id"] == "SNP-000001"
    assert p["params_json"]["kind"] == "candidate_comparison"
    assert [c["candidate_id"] for c in p["params_json"]["candidates"]] == ["C1", "C2"]
    # same payload is idempotent (no duplicate version/row)
    again = svc.create_candidate_comparison(
        tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001", candidates=candidates,
    )
    assert again["proposal_id"] == p["proposal_id"] and again["version"] == 1
    assert len(svc.list_versions(p["proposal_id"], tenant_id=TENANT, env_id=ENV)) == 1

    # candidate declaring another snapshot is rejected even if passed snapshot matches
    with pytest.raises(AppError) as exc:
        svc.create_candidate_comparison(
            tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001",
            candidates=[dict(candidates[0], snapshot_id="SNP-000002"), candidates[1]],
        )
    assert exc.value.code == ErrorCode.SNAPSHOT_CONFLICT

    revised, created = svc.revise(
        p["proposal_id"], tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001",
        candidates=[dict(candidates[0], cost_cents=900), candidates[1]], selected_candidate_id="C1",
    )
    assert created is True and revised["version"] == 2
    assert revised["payload_hash"] != p["payload_hash"]
    versions = svc.list_versions(p["proposal_id"], tenant_id=TENANT, env_id=ENV)
    assert [(v["version"], v["status"]) for v in versions] == [(1, "SUPERSEDED"), (2, "DRAFT")]
    assert versions[0]["params_json"]["candidates"] == p["params_json"]["candidates"]

    # same payload revision is idempotent
    same, created_again = svc.revise(
        p["proposal_id"], tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001",
        candidates=[dict(candidates[0], cost_cents=900), candidates[1]], selected_candidate_id="C1",
    )
    assert created_again is False and same["version"] == 2

    # cross-snapshot revision rejected
    with pytest.raises(AppError) as exc:
        svc.revise(p["proposal_id"], tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000002",
                   selected_candidate_id="C2")
    assert exc.value.code == ErrorCode.SNAPSHOT_CONFLICT
    # tenant isolation
    with pytest.raises(AppError) as exc:
        svc.get(p["proposal_id"], tenant_id="TNT-000002", env_id=ENV)
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_effect_record_pending_then_observed_with_confounders_and_scope_isolation(m3_db):
    svc = EffectRecordService(database=m3_db)
    rec = svc.create(
        tenant_id=TENANT, env_id=ENV, metric_key="fulfillment_risk_orders",
        baseline={"value": 3, "window": "2026-12-21/2026-12-27"},
        window={"start": "2026-12-28", "end": "2027-01-03"},
        confounders=[{"name": "holiday", "note": "节假日物流延迟"}],
        proposal_id="PRP-TEST-0001", change_id="CHG-TEST-0001", trace_id="trc-eff-" + uuid.uuid4().hex[:8],
    )
    assert rec["status"] == "PENDING_DATA" and rec["observed_json"] is None
    assert rec["confounders_json"] == [{"name": "holiday", "note": "节假日物流延迟"}]

    with pytest.raises(AppError) as exc:
        svc.observe(rec["effect_id"], tenant_id="TNT-000002", env_id=ENV, observed={"value": 1})
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND

    observed = svc.observe(
        rec["effect_id"], tenant_id=TENANT, env_id=ENV, observed={"value": 1, "source": "snapshot:SNP-000002"},
    )
    assert observed["status"] == "OBSERVED" and observed["observed_json"]["value"] == 1
    # identical observation idempotent; conflicting observation immutable
    assert svc.observe(rec["effect_id"], tenant_id=TENANT, env_id=ENV,
                       observed={"value": 1, "source": "snapshot:SNP-000002"})["status"] == "OBSERVED"
    with pytest.raises(AppError) as exc:
        svc.observe(rec["effect_id"], tenant_id=TENANT, env_id=ENV, observed={"value": 9})
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    direct = svc.create(
        tenant_id=TENANT, env_id=ENV, metric_key="voc_complaint_rate",
        baseline={"value": "12.00"}, window={"start": "2026-12-29", "end": "2027-01-04"},
        confounders={}, observed={"value": "11.00", "source": "signed_orders_window"},
    )
    assert direct["status"] == "OBSERVED"
    with pytest.raises(AppError):
        svc.create(
            tenant_id=TENANT, env_id=ENV, metric_key="voc_complaint_rate",
            baseline={"value": "12.00"}, window={"start": "2026-12-29", "end": "2027-01-04"},
            confounders={}, observed={},
        )
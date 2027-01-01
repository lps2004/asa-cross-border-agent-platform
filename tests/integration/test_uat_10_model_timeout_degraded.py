# -*- coding: utf-8 -*-
"""UAT-10: live model timeout retries within bound, keeps evidence/limits and degrades to rule mode."""
from __future__ import annotations

import httpx

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"


class _TimeoutClient:
    def __init__(self):
        self.calls = 0

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls += 1
        raise httpx.TimeoutException("simulated timeout")


def test_uat_10_model_timeout_degrades_explicitly_and_keeps_metrics_and_limitations(m3_db):
    client = _TimeoutClient()
    gateway = ModelGateway(
        ModelConfig(mode="live", api_key="test-key", max_retries=1, fallback_models=(), timeout_s=0.01),
        client=client, rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
    )
    engine = AnalysisEngine(database=m3_db, model_gateway=gateway)
    res = engine.run(AnalysisRequest(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="请为 WH-US-01 制定补货建议", warehouse_id="WH-US-01", as_of=AS_OF,
        scene="REPLENISHMENT",
    ))
    assert res.status == "DEGRADED"
    assert res.mode == "live" and res.effective_mode == "rule"
    assert res.degraded is True and res.degraded_reason == "MODEL_TIMEOUT"
    assert res.error_code == "MODEL_TIMEOUT" and res.verdict == "PASS"
    # bounded: four model purposes (a02 + a03 + a07 + a08), each = 1 initial + 1 retry
    assert client.calls == 8
    assert res.report_id
    report = next(a for a in res.artifacts if a["kind"] == "ANALYSIS_REPORT")
    assert report["kind"] == "ANALYSIS_REPORT"
    assert "补货" in res.summary
    assert res.usage["used"]["tool_calls"] == 4
    # per purpose: 2 failed live attempts + 1 rule fallback (a02/a03/a07/a08)
    assert res.usage["used"]["model_calls"] == 12
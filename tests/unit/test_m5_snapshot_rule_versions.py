# -*- coding: utf-8 -*-
"""M5 Task 8 unit checks: rule/metric version sources & hash sensitivity."""
from __future__ import annotations

from app.metrics.definitions import RULE_VERSIONS
from app.metrics.service import compute_snapshot_hash, rule_version_sources


def _hash(sources):
    return compute_snapshot_hash(
        tenant_id="TNT-000001", env_id="ENV-000001",
        as_of="2026-12-28T12:00:00.000", version=1, sources=sources, metrics=[],
    )


def test_rule_version_sources_are_metric_rows_with_stable_hashes():
    sources = rule_version_sources()
    assert [s["source_id"] for s in sources] == [
        "supply:SP-2026-12-v1", "aftersales:RP-2026-12-v1", "metric_layer:v1",
    ]
    assert all(s["source_type"] == "METRIC" for s in sources)
    assert all(len(s["hash"]) == 64 for s in sources)
    assert rule_version_sources() == sources


def test_rule_version_sources_change_hash_and_identical_inputs_stay_stable(monkeypatch):
    base_sources = rule_version_sources()
    base = _hash(base_sources)
    assert _hash(rule_version_sources()) == base

    monkeypatch.setitem(RULE_VERSIONS, "supply", "SP-2026-12-v2")
    changed_sources = rule_version_sources()
    assert changed_sources[0]["source_id"] == "supply:SP-2026-12-v2"
    assert _hash(changed_sources) != base
    assert _hash(changed_sources) == _hash(rule_version_sources())
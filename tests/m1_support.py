# -*- coding: utf-8 -*-
"""Shared M1 integration-test DB cleanup helpers (asa_intel_test only)."""
from __future__ import annotations

from tests.conftest import connect_root

M1_TABLES_DELETE_ORDER = (
    "import_jobs",
    "graph_projections",
    "metric_values",
    "snapshot_sources",
    "analysis_snapshots",
    "standard_projections",
    "raw_records",
    "entity_maps",
    "quality_issues",
    "webhook_events",
    "sync_cursors",
    "connector_authority",
    "connectors",
)


def clean_intel_m1(intel_test_db: str) -> None:
    conn = connect_root()
    try:
        with conn.cursor() as cur:
            for table in M1_TABLES_DELETE_ORDER:
                cur.execute(f"DELETE FROM `{intel_test_db}`.`{table}`")
    finally:
        conn.close()
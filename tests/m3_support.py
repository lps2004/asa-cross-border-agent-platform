# -*- coding: utf-8 -*-
"""Cleanup helpers for M3 intel/control test tables (append-only audit_log left intact)."""
from __future__ import annotations

from tests.conftest import connect_root
from tests.m2_support import clean_intel_m2

M3_INTEL_TABLES = (
    "memory_items",
    "skill_registry",
    "mcp_endpoints",
    "effect_records",
    "proposals",
    "alerts",
    "report_claims",
    "analysis_reports",
    "query_audits",
    "evidence_refs",
    "agent_artifacts",
    "agent_messages",
    "task_nodes",
    "analysis_plans",
    "analysis_tasks",
    "metric_values",
    "graph_projections",
    "snapshot_sources",
    "analysis_snapshots",
)


def clean_intel_m3(db: str) -> None:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            for table in M3_INTEL_TABLES:
                cur.execute(f"DELETE FROM `{table}`")
    finally:
        conn.close()
    clean_intel_m2(db)


def clean_control_m3(database: str = "asa_control_test") -> None:
    conn = connect_root(database)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM delegations")
            cur.execute("DELETE FROM agent_runs")
            cur.execute("DELETE FROM runs")
            cur.execute("DELETE FROM sessions")
    finally:
        conn.close()
# -*- coding: utf-8 -*-
"""Cleanup helpers for M2 intel test tables (audit_log is append-only and left intact)."""
from __future__ import annotations

from tests.conftest import connect_root
from tests.m1_support import clean_intel_m1


def clean_intel_m2(db: str) -> None:
    clean_intel_m1(db)
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM knowledge_chunks")
            cur.execute("DELETE FROM knowledge_versions")
            cur.execute("DELETE FROM knowledge_docs")
            cur.execute("DELETE FROM tool_registry")
    finally:
        conn.close()
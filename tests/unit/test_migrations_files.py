# -*- coding: utf-8 -*-
"""Static checks for frozen v0.3 migration files."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_FILES = {
    "migrations/control/0001_init.sql",
    "migrations/control/0002_v03_crm_ticket.sql",
    "migrations/supply/0001_init.sql",
    "migrations/trade/0001_init.sql",
    "migrations/intel/0001_init.sql",
}


def test_migration_files_exist():
    for rel in MIGRATION_FILES:
        path = ROOT / rel
        assert path.is_file(), rel
        assert path.stat().st_size > 1000, rel


def test_control_extension_is_schema_agnostic():
    sql = (ROOT / "migrations/control/0002_v03_crm_ticket.sql").read_text(encoding="utf-8")
    assert "asa_control." not in sql
    assert sql.count("ALTER TABLE ") == 8
    for constraint in ("ck_changes_domain", "ck_changes_action", "ck_changes_amt", "ck_tasks_kind"):
        assert constraint in sql


def test_migrations_are_append_only_without_destructive_sql():
    for rel in MIGRATION_FILES:
        sql = (ROOT / rel).read_text(encoding="utf-8")
        # Strip comment lines before scanning.
        body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
        assert not re.search(r"\b(DROP\s+(TABLE|DATABASE|SCHEMA)|TRUNCATE)\b", body, re.I), rel


def test_control_ddl_has_v02_base_and_v03_alter_chain():
    control = (ROOT / "migrations/control/0001_init.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE schema_migrations" in control
    assert "CREATE TABLE agent_runs" in control
    assert "CREATE TABLE delegations" in control
    assert "domain IN ('supply', 'aftersales')" in control
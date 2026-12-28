# -*- coding: utf-8 -*-
"""asa_intel connection helper (asa_intel_app)."""
from __future__ import annotations

import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import _env  # noqa: E402


def intel_connect(database: str | None = None, *, autocommit: bool = False):
    """Open a connection to asa_intel as the least-privilege asa_intel_app account."""
    _env.load_env()
    root_cfg = _env.mysql_root_config()
    intel_cfg = _env.schema_topology()["intel"]
    return pymysql.connect(
        host=root_cfg["host"],
        port=root_cfg["port"],
        user=intel_cfg["user"],
        password=intel_cfg["password"],
        database=database or intel_cfg["name"],
        charset="utf8mb4",
        autocommit=autocommit,
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
    )


def test_database() -> str:
    return _env.schema_topology()["intel"]["test_name"]
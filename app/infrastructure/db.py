# -*- coding: utf-8 -*-
"""Schema-scoped MySQL connection helpers for M2 domain services."""
from __future__ import annotations

import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import _env  # noqa: E402


def business_connect(
    schema_key: str,
    database: str | None = None,
    *,
    autocommit: bool = True,
    dict_cursor: bool = True,
):
    """Connect to asa_supply / asa_trade / asa_intel using least-privilege accounts."""
    _env.load_env()
    root_cfg = _env.mysql_root_config()
    topo = _env.schema_topology()
    if schema_key not in topo:
        raise KeyError(f"unknown schema_key: {schema_key}")
    cfg = topo[schema_key]
    user_key = "user" if schema_key != "intel" else "user"
    return pymysql.connect(
        host=root_cfg["host"],
        port=root_cfg["port"],
        user=cfg[user_key],
        password=cfg["password"],
        database=database or cfg["name"],
        charset="utf8mb4",
        autocommit=autocommit,
        cursorclass=pymysql.cursors.DictCursor if dict_cursor else pymysql.cursors.Cursor,
        connect_timeout=5,
    )
# -*- coding: utf-8 -*-
"""Minimal .env loader and MySQL topology helpers shared by scripts."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def load_env(path: str | Path | None = None) -> None:
    """Load KEY=VALUE lines from .env without overriding process env vars."""
    p = Path(path) if path else ROOT / ".env"
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def mysql_root_config() -> dict[str, Any]:
    load_env()
    return {
        "host": env("ASA_MYSQL_HOST", "127.0.0.1"),
        "port": int(env("ASA_MYSQL_PORT", "33306") or "33306"),
        "user": env("ASA_MYSQL_ROOT_USER", "root"),
        "password": env("ASA_MYSQL_ROOT_PASSWORD", "asa_root_dev"),
        "charset": "utf8mb4",
    }


def schema_topology() -> dict[str, dict[str, str]]:
    """Return schema/account topology for the four ASA business schemas."""
    load_env()
    return {
        "control": {
            "name": env("ASA_CONTROL_DB_NAME", "asa_control"),
            "test_name": env("ASA_CONTROL_DB_TEST_NAME", "asa_control_test"),
            "user": env("ASA_CONTROL_DB_USER", "asa_app"),
            "password": env("ASA_CONTROL_DB_PASSWORD", "asa_app_dev"),
        },
        "supply": {
            "name": env("ASA_SUPPLY_DB_NAME", "asa_supply"),
            "test_name": env("ASA_SUPPLY_DB_TEST_NAME", "asa_supply_test"),
            "user": env("ASA_SUPPLY_DB_USER", "asa_supply"),
            "password": env("ASA_SUPPLY_DB_PASSWORD", "asa_supply_dev"),
        },
        "trade": {
            "name": env("ASA_TRADE_DB_NAME", "asa_trade"),
            "test_name": env("ASA_TRADE_DB_TEST_NAME", "asa_trade_test"),
            "user": env("ASA_TRADE_DB_USER", "asa_trade"),
            "password": env("ASA_TRADE_DB_PASSWORD", "asa_trade_dev"),
        },
        "intel": {
            "name": env("ASA_INTEL_DB_NAME", "asa_intel"),
            "test_name": env("ASA_INTEL_DB_TEST_NAME", "asa_intel_test"),
            "user": env("ASA_INTEL_DB_USER", "asa_intel_app"),
            "password": env("ASA_INTEL_DB_PASSWORD", "asa_intel_dev"),
        },
    }
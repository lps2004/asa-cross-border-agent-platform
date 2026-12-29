# -*- coding: utf-8 -*-
"""Readiness probe for the local Neo4j service (no credentials printed)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neo4j import GraphDatabase  # noqa: E402

from app.graph.config import Neo4jConfig  # noqa: E402


def main() -> int:
    cfg = Neo4jConfig.from_env()
    use_admin = "--admin" in sys.argv[1:]
    if use_admin:
        cfg.validate_admin()
        auth = (cfg.admin_user, cfg.admin_password)
    else:
        cfg.validate_reader()
        auth = (cfg.user, cfg.password)
    driver = GraphDatabase.driver(cfg.uri, auth=auth, connection_timeout=5)
    try:
        with driver.session(database=cfg.database) as session:
            value = session.run("RETURN 1 AS ok").single()["ok"]
            return 0 if value == 1 else 1
    finally:
        driver.close()


if __name__ == "__main__":
    raise SystemExit(main())
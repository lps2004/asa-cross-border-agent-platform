# -*- coding: utf-8 -*-
"""Idempotent Neo4j user bootstrap: separate projection writer and analysis reader credentials.

Neo4j 5.26 Community Edition does not support custom roles/privileges (SHOW ROLES / GRANT are
Enterprise-only).  We still keep distinct writer/reader accounts for credential separation and
enforce read-only in the application: fixed parameterized templates, a Cypher guard, and
driver read-access transactions (``execute_read``).  This limitation is documented and tested;
we never claim database-level RBAC on Community.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neo4j import GraphDatabase  # noqa: E402

from app.graph.config import GraphConfigError, Neo4jConfig  # noqa: E402

READER_ROLE = "asa_graph_reader"
WRITER_ROLE = "asa_graph_writer"


def _quote_literal(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def init_roles(cfg: Neo4jConfig | None = None) -> dict[str, str]:
    cfg = cfg or Neo4jConfig.from_env()
    cfg.validate_admin()
    cfg.validate_reader()
    cfg.validate_writer()
    driver = GraphDatabase.driver(cfg.uri, auth=(cfg.admin_user, cfg.admin_password))
    try:
        with driver.session(database=cfg.database) as session:
            users = {r["user"] for r in session.run("SHOW USERS")}
            # Community refuses CREATE USER ... IF NOT EXISTS; inspect SHOW USERS first.
            for user in (cfg.user, cfg.write_user):
                if user in users:
                    continue
                session.run(
                    f"CREATE USER {user} SET PASSWORD {_quote_literal(cfg.password if user == cfg.user else cfg.write_password)} "
                    "CHANGE NOT REQUIRED"
                ).consume()
            # Passwords are set at creation; repeated bootstrap leaves existing users untouched
            # (Neo4j rejects ALTER to the same password, and we do not reset credentials here).
    finally:
        driver.close()
    return {
        "database": cfg.database,
        "reader": cfg.user,
        "writer": cfg.write_user,
        "rbac_supported": False,
        "readonly_enforcement": "application_guard_and_read_transaction",
    }


if __name__ == "__main__":
    try:
        result = init_roles()
        print(
            f"NEO4J USERS OK: database={result['database']} reader={result['reader']} "
            f"writer={result['writer']} rbac_supported={result['rbac_supported']}"
        )
    except GraphConfigError as exc:
        raise SystemExit(f"NEO4J CONFIG ERROR: {exc}") from None
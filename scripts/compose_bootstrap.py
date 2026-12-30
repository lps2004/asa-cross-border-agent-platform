# -*- coding: utf-8 -*-
"""One-shot bootstrap for the Docker Compose demo stack.

Waits for MySQL/Neo4j, then runs the existing idempotent bootstrap and canonical
seed scripts. It deliberately adds no seed logic of its own: local development
and Compose both converge on the same canonical dev data.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import _env  # noqa: E402

# (script, arguments) in execution order; exported for the static contract test.
BOOTSTRAP_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("scripts/init_neo4j_roles.py",),
    ("scripts/check_neo4j_ready.py",),
    ("scripts/bootstrap_db.py", "--env", "dev"),
    ("scripts/seed_fixtures.py", "--env", "dev"),
    ("scripts/seed_m2.py", "--dev-only"),
    ("scripts/seed_supply.py", "--env", "dev"),
    ("scripts/seed_trade.py", "--env", "dev"),
    ("scripts/seed_m3.py", "--dev-only"),
    ("scripts/build_graph_projection.py", "--database", "asa_intel"),
)


def wait_for_mysql(*, attempts: int = 60, delay_s: float = 2.0) -> None:
    import pymysql

    last_error: Exception | None = None
    for _ in range(attempts):
        try:
            conn = pymysql.connect(connect_timeout=3, autocommit=True, **_env.mysql_root_config())
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            finally:
                conn.close()
            return
        except Exception as exc:  # noqa: BLE001 - startup wait reports final error only
            last_error = exc
            time.sleep(delay_s)
    raise RuntimeError(f"MySQL did not become ready in time: {last_error}") from last_error


def wait_for_neo4j(*, attempts: int = 60, delay_s: float = 2.0) -> None:
    from neo4j import GraphDatabase

    from app.graph.config import Neo4jConfig

    cfg = Neo4jConfig.from_env()
    last_error: Exception | None = None
    for _ in range(attempts):
        driver = None
        try:
            driver = GraphDatabase.driver(cfg.uri, auth=(cfg.admin_user, cfg.admin_password))
            with driver.session(database=cfg.database) as session:
                session.run("RETURN 1").consume()
            return
        except Exception as exc:  # noqa: BLE001 - startup wait reports final error only
            last_error = exc
            time.sleep(delay_s)
        finally:
            if driver is not None:
                driver.close()
    raise RuntimeError(f"Neo4j did not become ready in time: {last_error}") from last_error


def run_commands(commands: Sequence[Sequence[str]] = BOOTSTRAP_COMMANDS) -> None:
    for command in commands:
        printable = " ".join(command)
        print(f"[compose-bootstrap] {printable}", flush=True)
        subprocess.run([sys.executable, *command], cwd=ROOT, check=True)


def main() -> int:
    wait_for_mysql()
    wait_for_neo4j()
    run_commands()
    print("[compose-bootstrap] canonical demo data ready", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
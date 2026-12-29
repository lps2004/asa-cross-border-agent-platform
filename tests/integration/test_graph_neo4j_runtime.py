# -*- coding: utf-8 -*-
"""M8 integration: real Neo4j 5.26 container, distinct writer/reader accounts, idempotent bootstrap."""
from __future__ import annotations

import socket

from neo4j import GraphDatabase

from app.graph.config import Neo4jConfig
from scripts.init_neo4j_roles import init_roles


def test_neo4j_container_ports_and_reader_connection():
    cfg = Neo4jConfig.from_env()
    cfg.validate_reader()
    # Local ports are bound by the asa-neo4j container.
    for port in (17687, 17474):
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            pass
    driver = GraphDatabase.driver(cfg.uri, auth=(cfg.user, cfg.password), connection_timeout=5)
    try:
        with driver.session(database=cfg.database) as session:
            assert session.run("RETURN 1 AS ok").single()["ok"] == 1
    finally:
        driver.close()


def test_writer_reader_accounts_distinct_and_bootstrap_idempotent():
    cfg = Neo4jConfig.from_env()
    assert cfg.user and cfg.write_user and cfg.user != cfg.write_user
    first = init_roles(cfg)
    second = init_roles(cfg)
    assert first == second
    assert first["rbac_supported"] is False
    assert first["readonly_enforcement"] == "application_guard_and_read_transaction"
    admin = GraphDatabase.driver(cfg.uri, auth=(cfg.admin_user, cfg.admin_password))
    try:
        with admin.session(database=cfg.database) as session:
            users = {r["user"] for r in session.run("SHOW USERS")}
            assert {cfg.user, cfg.write_user, cfg.admin_user} <= users
    finally:
        admin.close()
    for user, password in ((cfg.user, cfg.password), (cfg.write_user, cfg.write_password)):
        drv = GraphDatabase.driver(cfg.uri, auth=(user, password))
        try:
            with drv.session(database=cfg.database) as session:
                assert session.run("RETURN 1 AS ok").single()["ok"] == 1
        finally:
            drv.close()
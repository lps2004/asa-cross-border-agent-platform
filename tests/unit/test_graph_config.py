# -*- coding: utf-8 -*-
"""M8 unit: Neo4j config validation and credential redaction (no real secrets in source)."""
from __future__ import annotations

import pytest

from app.graph.config import GraphConfigError, Neo4jConfig, redact_text


def test_config_requires_valid_uri_and_reader_credentials(monkeypatch):
    monkeypatch.setenv("ASA_NEO4J_URI", "http://127.0.0.1:17687")
    monkeypatch.setenv("ASA_NEO4J_USER", "reader")
    monkeypatch.setenv("ASA_NEO4J_PASSWORD", "secret-reader")
    monkeypatch.setenv("ASA_NEO4J_WRITE_USER", "writer")
    monkeypatch.setenv("ASA_NEO4J_WRITE_PASSWORD", "secret-writer")
    with pytest.raises(GraphConfigError):
        Neo4jConfig.from_env()

    monkeypatch.setenv("ASA_NEO4J_URI", "bolt://127.0.0.1:17687")
    cfg = Neo4jConfig.from_env()
    assert cfg.database == "neo4j" and cfg.uri.startswith("bolt://")
    assert cfg.redacted() == {
        "uri": "bolt://127.0.0.1:17687", "database": "neo4j",
        "user": "reader", "write_user": "writer", "admin_user": cfg.admin_user,
    }
    assert "secret" not in repr(cfg.redacted())

    monkeypatch.setenv("ASA_NEO4J_USER", "")
    with pytest.raises(GraphConfigError):
        Neo4jConfig.from_env().validate_reader()
    assert redact_text("failed for secret-reader at bolt://host", ["secret-reader"]) == (
        "failed for *** at bolt://host"
    )
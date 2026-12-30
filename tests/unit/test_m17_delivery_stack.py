# -*- coding: utf-8 -*-
"""M17 static contracts for the one-command Docker Compose demo stack."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_compose_defines_expected_services_health_and_ports():
    compose = _read("compose.yaml")
    text = compose.lower()
    for service in ("mysql:", "neo4j:", "bootstrap:", "runtime:", "vendor-gateway:", "web:"):
        assert re.search(rf"(?m)^  {re.escape(service)}", compose), service
    assert "service_healthy" in text
    assert "service_completed_successfully" in text
    assert "python -c \"import urllib.request" in compose or "urllib.request.urlopen" in compose
    assert "asa_runtime_port:-8030" in text
    assert "asa_web_port:-5174" in text
    assert "asa_vendor_port:-8051" in text

    # Databases stay on the internal compose network; only runtime/vendor/web publish ports.
    mysql_block = compose.split("  mysql:", 1)[1].split("  neo4j:", 1)[0]
    neo4j_block = compose.split("  neo4j:", 1)[1].split("  bootstrap:", 1)[0]
    assert "ports:" not in mysql_block
    assert "ports:" not in neo4j_block
    runtime_block = compose.split("  runtime:", 1)[1].split("  vendor-gateway:", 1)[0]
    web_block = compose.split("  web:", 1)[1]
    assert "asa_runtime_port" in runtime_block.lower()
    assert "asa_web_port" in web_block.lower()


def test_compose_bootstrap_wires_existing_scripts_without_new_seed_logic():
    compose = _read("compose.yaml")
    assert "scripts/compose_bootstrap.py" in compose
    from scripts.compose_bootstrap import BOOTSTRAP_COMMANDS

    flat = [" ".join(cmd) for cmd in BOOTSTRAP_COMMANDS]
    expected = [
        "scripts/init_neo4j_roles.py",
        "scripts/check_neo4j_ready.py",
        "scripts/bootstrap_db.py --env dev",
        "scripts/seed_fixtures.py --env dev",
        "scripts/seed_m2.py --dev-only",
        "scripts/seed_supply.py --env dev",
        "scripts/seed_trade.py --env dev",
        "scripts/seed_m3.py --dev-only",
        "scripts/build_graph_projection.py --database asa_intel",
    ]
    assert flat == expected


def test_nginx_serves_spa_and_disables_buffering_for_sse():
    nginx = _read("web/nginx.conf")
    assert "proxy_buffering off" in nginx
    assert "proxy_cache off" in nginx
    assert "try_files $uri $uri/ /index.html" in nginx
    assert "runtime:8030" in nginx
    assert "location /api/" in nginx
    assert "location = /ready" in nginx
    assert "location = /health" in nginx


def test_dockerfiles_and_dockerignore_are_pinned_for_reproducible_builds():
    backend = _read("Dockerfile")
    assert "python:3.13-slim" in backend
    assert "requirements.txt" in backend
    assert "uvicorn" in backend
    assert "app.api.main:create_app" in backend
    assert "--factory" in backend

    web = _read("web/Dockerfile")
    assert "node:24" in web
    assert "pnpm@11.5.0" in web
    assert "pnpm-workspace.yaml" in web
    assert "pnpm install --frozen-lockfile" in web
    assert "pnpm build" in web
    assert "nginx:1.27-alpine" in web
    assert "/web/dist" in web

    ignore = _read(".dockerignore")
    for token in (".git", ".venv", "web/node_modules", "web/dist", "data/backups", "*.log"):
        assert token in ignore, token
    web_ignore = _read("web/.dockerignore")
    for token in ("node_modules", "dist", "test-results", "playwright-report"):
        assert token in web_ignore, token


def test_ci_has_compose_build_job():
    ci = _read(".github/workflows/ci.yml")
    assert "compose-build:" in ci
    assert "docker compose config -q" in ci
    assert "docker compose build" in ci
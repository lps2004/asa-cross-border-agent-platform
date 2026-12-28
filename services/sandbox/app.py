# -*- coding: utf-8 -*-
"""M1 sandbox FastAPI app on :8050.

Four implemented standard adapter families (ERP/OMS/WMS/CRM) plus explicit
FINANCE/CHANNEL placeholders. Never deployed to production.
"""
from __future__ import annotations

import os

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from app.connectors.capabilities import CONNECTOR_CAPABILITIES, SEEDED_KINDS, capabilities_for
from services.sandbox.fixtures import AS_OF, domain_records, scope_allowed


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error_code": code, "detail": detail})


def _guard_enabled() -> JSONResponse | None:
    if os.environ.get("SANDBOX_ENABLED", "1") == "0":
        return _error(503, "SANDBOX_DISABLED", "sandbox is disabled via SANDBOX_ENABLED=0")
    return None


def _kind_or_error(kind: str) -> tuple[str | None, JSONResponse | None]:
    k = kind.upper()
    if k not in SEEDED_KINDS:
        return None, _error(404, "CONNECTOR_NOT_FOUND", f"unknown connector kind: {kind}")
    return k, None


def _implemented_or_error(kind: str) -> JSONResponse | None:
    if not CONNECTOR_CAPABILITIES[kind]["implemented"]:
        return _error(501, "CONNECTOR_UNSUPPORTED", f"{kind} connector is an M1 placeholder")
    return None


def _validate_scope(tenant_id: str, env_id: str) -> JSONResponse | None:
    if not scope_allowed(tenant_id, env_id):
        return _error(404, "NOT_FOUND", f"scope not present in sandbox fixtures: {tenant_id}/{env_id}")
    return None


def _domain_records_or_error(kind: str, domain: str) -> tuple[list[dict] | None, JSONResponse | None]:
    caps = capabilities_for(kind)
    if domain not in caps["read_domains"]:
        return None, _error(400, "INVALID_ARGUMENT", f"{kind} does not support domain {domain}")
    return domain_records(domain), None


def create_app() -> FastAPI:
    app = FastAPI(title="ASA M1 Sandbox Connector Service", version="0.3.0-m1")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "asa-sandbox", "enabled": os.environ.get("SANDBOX_ENABLED", "1") != "0"}

    @app.get("/v1/{kind}/capabilities")
    def capabilities(kind: str):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return capabilities_for(k)

    @app.get("/v1/{kind}/test-connection")
    def test_connection(kind: str, tenant_id: str = Query(...), env_id: str = Query(...)):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        if (resp := _implemented_or_error(k)) is not None:
            return resp
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        return {"ok": True, "kind": k, "tenant_id": tenant_id, "env_id": env_id}

    @app.get("/v1/{kind}/domains/{domain}/records")
    def pull_records(
        kind: str,
        domain: str,
        tenant_id: str = Query(...),
        env_id: str = Query(...),
        cursor: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        if (resp := _implemented_or_error(k)) is not None:
            return resp
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        records, err = _domain_records_or_error(k, domain)
        if err is not None:
            return err
        start = 0
        if cursor not in (None, ""):
            if not str(cursor).isdigit():
                return _error(400, "INVALID_ARGUMENT", f"invalid cursor: {cursor}")
            start = int(cursor)
        page = records[start:start + limit]
        next_cursor = page[-1]["cursor"] if page else cursor
        has_more = (start + len(page)) < len(records)
        return {
            "domain": domain,
            "records": page,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "as_of": AS_OF,
        }

    @app.get("/v1/{kind}/domains/{domain}/read")
    def read_domain(
        kind: str,
        domain: str,
        tenant_id: str = Query(...),
        env_id: str = Query(...),
    ):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        if (resp := _implemented_or_error(k)) is not None:
            return resp
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        records, err = _domain_records_or_error(k, domain)
        if err is not None:
            return err
        return {"domain": domain, "records": records, "as_of": AS_OF}

    @app.post("/v1/{kind}/write-action")
    async def write_action(kind: str, request: Request):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return _error(501, "CONNECTOR_UNSUPPORTED", f"{k} write_action is not implemented in M1 sandbox")

    @app.post("/v1/{kind}/receipts/query")
    async def query_receipt(kind: str, request: Request):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return _error(501, "CONNECTOR_UNSUPPORTED", f"{k} query_receipt is not implemented in M1 sandbox")

    @app.post("/v1/{kind}/webhook/verify")
    async def webhook_verify(kind: str, request: Request):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return _error(501, "CONNECTOR_UNSUPPORTED", f"{k} webhook_verify is not implemented in M1 sandbox")

    return app


app = create_app()
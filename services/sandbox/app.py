# -*- coding: utf-8 -*-
"""M5 local sandbox FastAPI app on :8050 (never deployed to production).

All six connector families are readable. Write/receipt actions stay unsupported
by design. Sandbox boundaries: SANDBOX_ENABLED=0 / ASA_SANDBOX_ENABLED=0 or
ASA_ENV=production disables every business endpoint; deterministic fault
scenarios are selectable via SANDBOX_SCENARIO or X-ASA-Sandbox-Scenario.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from app.connectors.capabilities import CONNECTOR_CAPABILITIES, SEEDED_KINDS, capabilities_for
from services.sandbox.fixtures import AS_OF, SCENARIO_HEADER, SCENARIOS, domain_records, scope_allowed


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error_code": code, "detail": detail})


def _enabled() -> bool:
    if os.environ.get("SANDBOX_ENABLED", "1") == "0":
        return False
    if os.environ.get("ASA_SANDBOX_ENABLED", "1") == "0":
        return False
    if os.environ.get("ASA_ENV", "local").strip().lower() == "production":
        return False
    return True


def _guard_enabled() -> JSONResponse | None:
    if not _enabled():
        return _error(503, "SANDBOX_DISABLED", "sandbox is disabled in this environment")
    return None


def _scenario(request: Request) -> tuple[str | None, JSONResponse | None]:
    raw = request.headers.get(SCENARIO_HEADER) or os.environ.get("SANDBOX_SCENARIO", "BASELINE")
    scenario = str(raw or "BASELINE").strip().upper()
    if scenario not in SCENARIOS:
        return None, _error(400, "INVALID_ARGUMENT", f"unknown sandbox scenario: {scenario}")
    if scenario == "PERMISSION_REVOKED":
        return scenario, _error(403, "PERMISSION_REVOKED", "sandbox scenario revokes connector permission")
    return scenario, None


def _kind_or_error(kind: str) -> tuple[str | None, JSONResponse | None]:
    k = kind.upper()
    if k not in SEEDED_KINDS:
        return None, _error(404, "CONNECTOR_NOT_FOUND", f"unknown connector kind: {kind}")
    return k, None


def _validate_scope(tenant_id: str, env_id: str) -> JSONResponse | None:
    if not scope_allowed(tenant_id, env_id):
        return _error(404, "NOT_FOUND", f"scope not present in sandbox fixtures: {tenant_id}/{env_id}")
    return None


def _domain_records_or_error(kind: str, domain: str, scenario: str):
    caps = capabilities_for(kind)
    if not caps.get("implemented") or domain not in caps["read_domains"]:
        return None, _error(400, "INVALID_ARGUMENT", f"{kind} does not support domain {domain}")
    return domain_records(domain, scenario), None


def create_app() -> FastAPI:
    app = FastAPI(title="ASA M5 Sandbox Connector Service", version="0.3.0-m5")

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "asa-sandbox",
            "enabled": _enabled(),
            "scenario": os.environ.get("SANDBOX_SCENARIO", "BASELINE").upper(),
            "scenarios": list(SCENARIOS),
        }

    @app.get("/v1/{kind}/capabilities")
    def capabilities(kind: str, request: Request):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return capabilities_for(k)

    @app.get("/v1/{kind}/test-connection")
    def test_connection(kind: str, request: Request, tenant_id: str = Query(...), env_id: str = Query(...)):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        scenario, err = _scenario(request)
        if err is not None:
            return err
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        return {"ok": True, "kind": k, "tenant_id": tenant_id, "env_id": env_id, "scenario": scenario}

    @app.get("/v1/{kind}/domains/{domain}/records")
    def pull_records(
        kind: str,
        domain: str,
        request: Request,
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
        scenario, err = _scenario(request)
        if err is not None:
            return err
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        records, err = _domain_records_or_error(k, domain, scenario)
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
            "scenario": scenario,
        }

    @app.get("/v1/{kind}/domains/{domain}/read")
    def read_domain(
        kind: str,
        domain: str,
        request: Request,
        tenant_id: str = Query(...),
        env_id: str = Query(...),
    ):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        scenario, err = _scenario(request)
        if err is not None:
            return err
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        records, err = _domain_records_or_error(k, domain, scenario)
        if err is not None:
            return err
        return {"domain": domain, "records": records, "as_of": AS_OF, "scenario": scenario}

    @app.post("/v1/{kind}/write-action")
    async def write_action(kind: str, request: Request):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return _error(501, "CONNECTOR_UNSUPPORTED", f"{k} write_action is not declared")

    @app.post("/v1/{kind}/receipts/query")
    async def query_receipt(kind: str, request: Request):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        return _error(501, "CONNECTOR_UNSUPPORTED", f"{k} receipt_query is not declared")

    @app.post("/v1/{kind}/webhook/verify")
    async def webhook_verify(
        kind: str,
        request: Request,
        tenant_id: str = Query(...),
        env_id: str = Query(...),
    ):
        if (resp := _guard_enabled()) is not None:
            return resp
        k, err = _kind_or_error(kind)
        if err is not None:
            return err
        if not CONNECTOR_CAPABILITIES[k]["webhook"]:
            return _error(501, "CONNECTOR_UNSUPPORTED", f"{k} webhook is not declared")
        if (resp := _validate_scope(tenant_id, env_id)) is not None:
            return resp
        headers = {key.lower(): value for key, value in request.headers.items()}
        ts_raw = headers.get("x-asa-timestamp")
        sig_raw = headers.get("x-asa-signature")
        event_id = headers.get("x-asa-event-id")
        if not ts_raw or not sig_raw or not event_id:
            return _error(400, "WEBHOOK_SIGNATURE_INVALID", "missing X-ASA-Timestamp/Signature/Event-Id")
        try:
            ts = int(ts_raw)
        except (TypeError, ValueError):
            return _error(400, "WEBHOOK_TIMESTAMP_INVALID", "timestamp must be unix seconds")
        if abs(int(time.time()) - ts) > 300:
            return _error(400, "WEBHOOK_TIMESTAMP_INVALID", "timestamp outside +/-300s window")
        body = await request.body()
        if len(body) > 1_048_576:
            return _error(400, "INVALID_ARGUMENT", "webhook payload exceeds 1MiB")
        secret = os.environ.get("ASA_SANDBOX_WEBHOOK_SECRET", "")
        if not secret:
            return _error(400, "WEBHOOK_SIGNATURE_INVALID", "sandbox webhook secret not configured")
        expected = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + body, hashlib.sha256).hexdigest()
        supplied = str(sig_raw).strip().lower()
        if supplied.startswith("sha256="):
            supplied = supplied[7:]
        if not hmac.compare_digest(expected, supplied):
            return _error(400, "WEBHOOK_SIGNATURE_INVALID", "invalid HMAC-SHA256 signature")
        return {
            "ok": True, "kind": k, "event_id": event_id, "timestamp": ts,
            "payload_hash": hashlib.sha256(body).hexdigest(),
        }

    return app


app = create_app()
# -*- coding: utf-8 -*-
"""M5 Task 4: authorized file import (import_only) progress/dead-letter/retry/audit."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.import_service import ImportService
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


def _setup(m5_db):
    svc = ConnectorService(m5_db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "warehouses", "CON-WMS-01")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    return ImportService(m5_db)


def _row(ext_id: str, name: str = "仓") -> dict:
    return {
        "entity_type": "warehouse",
        "external_id": ext_id,
        "payload": {"warehouse_id": f"WH-{ext_id}", "name": name, "active": True},
        "source_updated_at": "2026-12-28T09:00:00+08:00",
        "as_of": AS_OF,
    }


def _jsonl(rows: list[dict | str]) -> bytes:
    lines = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_jsonl_import_isolates_bad_rows_and_never_moves_cursor(m5_db):
    ing = _setup(m5_db)
    content = _jsonl([_row("WMS-WH-901"), "{bad json", _row("WMS-WH-902")])
    trace = uuid4().hex
    job = ing.import_file("CON-WMS-01", "warehouses", "warehouses.jsonl", content,
                          scope="import_only", actor="U-1001", role_code="ADMIN", trace_id=trace)
    assert job["status"] == "PARTIAL"
    assert (job["total_rows"], job["processed_rows"], job["inserted_rows"], job["unchanged_rows"], job["invalid_rows"]) == (3, 3, 2, 0, 1)
    assert job["errors_json"][0]["code"] == "INVALID_ROW"
    assert job["errors_json"][0]["line"] == 2
    assert job["scope_kind"] == "import_only"

    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT external_id, version FROM raw_records WHERE connector_id='CON-WMS-01' ORDER BY external_id")
            assert cur.fetchall() == (("WMS-WH-901", 1), ("WMS-WH-902", 1))
            cur.execute("SELECT COUNT(*) FROM sync_cursors WHERE connector_id='CON-WMS-01'")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT action, trace_id FROM audit_log WHERE target=%s AND trace_id=%s ORDER BY audit_id", (job["job_id"], trace))
            audits = cur.fetchall()
    finally:
        root.close()
    assert [a[0] for a in audits] == ["import_started", "import_partial"]
    assert [a[1] for a in audits] == [trace, trace]
    assert ing.get_job(job["job_id"], tenant_id=T1, env_id=E1)["status"] == "PARTIAL"
    assert ing.get_job(job["job_id"], tenant_id="TNT-000002", env_id=E1) is None


def test_csv_import_and_duplicate_file_is_idempotent(m5_db):
    ing = _setup(m5_db)
    csv_text = (
        "entity_type,external_id,payload_json,source_updated_at,as_of\n"
        f"warehouse,WMS-WH-911,\"{{\"\"warehouse_id\"\":\"\"WH-911\"\",\"\"name\"\":\"\"仓\"\",\"\"active\"\":true}}\",2026-12-28T09:00:00+08:00,{AS_OF}\n"
        f"warehouse,WMS-WH-912,\"{{\"\"warehouse_id\"\":\"\"WH-912\"\",\"\"name\"\":\"\"仓\"\",\"\"active\"\":true}}\",2026-12-28T09:00:00+08:00,{AS_OF}\n"
    ).encode("utf-8")
    job = ing.import_file("CON-WMS-01", "warehouses", "WH.CSV", csv_text)
    assert job["status"] == "COMPLETED"
    assert (job["inserted_rows"], job["unchanged_rows"], job["invalid_rows"]) == (2, 0, 0)
    again = ing.import_file("CON-WMS-01", "warehouses", "WH.CSV", csv_text)
    assert again["job_id"] == job["job_id"] and again.get("idempotent") is True
    assert again["inserted_rows"] == 2
    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM raw_records WHERE connector_id='CON-WMS-01'")
            assert cur.fetchone()[0] == 2
            cur.execute("SELECT COUNT(*) FROM import_jobs WHERE connector_id='CON-WMS-01'")
            assert cur.fetchone()[0] == 1
    finally:
        root.close()


def test_import_requires_scope_authority_and_active_connector(m5_db):
    ing = _setup(m5_db)
    content = _jsonl([_row("WMS-WH-921")])
    with pytest.raises(AppError) as scope_err:
        ing.import_file("CON-WMS-01", "warehouses", "a.jsonl", content, scope="sync")
    assert scope_err.value.code == ErrorCode.INVALID_ARGUMENT

    svc = ConnectorService(m5_db)
    svc.register("CON-WMS-02", T1, E1, "WMS", "副本", "http://127.0.0.1:8050")
    svc.register("CON-WMS-DIS", T1, E1, "WMS", "停用", "http://127.0.0.1:8050", status="DISABLED")
    with pytest.raises(AppError) as auth_err:
        ing.import_file("CON-WMS-02", "warehouses", "a.jsonl", content)
    assert auth_err.value.code == ErrorCode.AUTHORITY_REQUIRED
    with pytest.raises(AppError) as dis_err:
        ing.import_file("CON-WMS-DIS", "warehouses", "a.jsonl", content)
    assert dis_err.value.code == ErrorCode.CONNECTOR_DISABLED
    with pytest.raises(AppError) as dom_err:
        ing.import_file("CON-WMS-01", "shops", "a.jsonl", content)
    assert dom_err.value.code == ErrorCode.CONNECTOR_UNSUPPORTED


def test_partial_interruption_then_retry_fills_without_duplicates(m5_db, monkeypatch):
    ing = _setup(m5_db)
    content = _jsonl([_row("WMS-WH-931"), _row("WMS-WH-932")])
    original = ImportService._insert_raw
    calls = {"n": 0}

    def flaky(cur, connector, record, observed_at):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated interruption")
        return original(cur, connector, record, observed_at)

    monkeypatch.setattr(ImportService, "_insert_raw", staticmethod(flaky))
    trace = uuid4().hex
    with pytest.raises(RuntimeError):
        ing.import_file("CON-WMS-01", "warehouses", "part.jsonl", content, trace_id=trace)
    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT job_id, status, processed_rows, inserted_rows, errors_json FROM import_jobs WHERE connector_id='CON-WMS-01'")
            row = cur.fetchone()
    finally:
        root.close()
    assert row[1] == "PARTIAL" and row[2] == 1 and row[3] == 1
    assert json.loads(row[4])[0]["code"] == "IMPORT_INTERRUPTED"

    monkeypatch.setattr(ImportService, "_insert_raw", staticmethod(original))
    trace2 = uuid4().hex
    retried = ing.retry_job(row[0], content, trace_id=trace2)
    assert retried["status"] == "COMPLETED"
    assert (retried["inserted_rows"], retried["unchanged_rows"], retried["invalid_rows"]) == (1, 1, 0)
    root = connect_root(m5_db)
    try:
        with root.cursor() as cur:
            cur.execute("SELECT external_id, version FROM raw_records WHERE connector_id='CON-WMS-01' ORDER BY external_id")
            assert cur.fetchall() == (("WMS-WH-931", 1), ("WMS-WH-932", 1))
            cur.execute("SELECT action FROM audit_log WHERE target=%s AND trace_id=%s ORDER BY audit_id", (row[0], trace))
            first_actions = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT action FROM audit_log WHERE target=%s AND trace_id=%s ORDER BY audit_id", (row[0], trace2))
            retry_actions = [r[0] for r in cur.fetchall()]
    finally:
        root.close()
    assert first_actions == ["import_started", "import_partial"]
    assert retry_actions == ["import_retry", "import_completed"]


def test_file_level_parse_failure_marks_failed_and_audits(m5_db):
    ing = _setup(m5_db)
    job = ing.import_file("CON-WMS-01", "warehouses", "bad.xlsx", b"not supported")
    assert job["status"] == "FAILED" and job["errors_json"][0]["code"] == "FILE_PARSE_ERROR"
    empty = ing.import_file("CON-WMS-01", "warehouses", "empty.jsonl", b"")
    assert empty["status"] == "FAILED"
    # UTF-8 decode failure
    bad_utf = ing.import_file("CON-WMS-01", "warehouses", "u.jsonl", b"\xff\xfe\x00")
    assert bad_utf["status"] == "FAILED"
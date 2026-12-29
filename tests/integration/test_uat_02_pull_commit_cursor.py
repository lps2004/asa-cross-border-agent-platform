# -*- coding: utf-8 -*-
"""UAT-02: pull commit cursor never passes uncommitted batch; retries keep one copy per event."""
from __future__ import annotations

import json

import pytest

from app.connectors.ports import ConnectorRecord, PullPage
from app.connectors.service import ConnectorService
from app.domain.errors import AppError, ErrorCode
from app.ingestion.import_service import ImportService
from app.ingestion.service import IngestionService
from tests.conftest import connect_root

T1, E1 = "TNT-000001", "ENV-000001"
AS_OF = "2026-12-28T12:00:00+08:00"


class PageAdapter:
    kind = "WMS"

    def __init__(self, pages):
        self.pages = list(pages)
        self.calls: list[str | None] = []

    def test_connection(self, tenant_id, env_id):
        return {"ok": True}

    def capabilities(self):
        return {"implemented": True, "read_domains": ["inventory"]}

    def pull_incremental(self, tenant_id, env_id, data_domain, *, cursor=None, limit=100):
        self.calls.append(cursor)
        if not self.pages:
            return PullPage(domain=data_domain, records=(), next_cursor=cursor, has_more=False)
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        records, next_cursor, has_more = page
        return PullPage(domain=data_domain, records=tuple(records), next_cursor=next_cursor, has_more=has_more)

    def webhook_verify(self, *a, **k):
        raise NotImplementedError

    def read_domain(self, *a, **k):
        return []

    def write_action(self, *a, **k):
        raise NotImplementedError

    def query_receipt(self, *a, **k):
        raise NotImplementedError


def _rec(external_id: str, qty: int, cursor: str = "1") -> ConnectorRecord:
    return ConnectorRecord(
        entity_type="inventory", external_id=external_id,
        payload={"warehouse_id": "WH-US-01", "on_hand_qty": qty, "in_transit_qty": 0, "reserved_qty": 0},
        source_updated_at="2026-12-28T10:00:00+08:00", as_of=AS_OF, cursor=cursor,
    )


def _count_raw(db: str) -> int:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM raw_records")
            return cur.fetchone()[0]
    finally:
        conn.close()


def test_malformed_record_rolls_back_batch_and_cursor_stays_until_commit(m5_db):
    svc = ConnectorService(m5_db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    ing = IngestionService(m5_db)

    bad_record = ConnectorRecord(
        entity_type="inventory", external_id="", payload={"on_hand_qty": 1},
        source_updated_at="2026-12-28T10:00:00+08:00", as_of=AS_OF, cursor="2",
    )
    with pytest.raises(AppError) as bad:
        ing.pull("CON-WMS-01", PageAdapter([([_rec("WMS-A", 10), bad_record], "2", False)]), "inventory")
    assert bad.value.code == ErrorCode.INVALID_ARGUMENT
    assert ing.get_cursor("CON-WMS-01", "inventory") is None
    assert _count_raw(m5_db) == 0  # first valid record rolled back with the batch

    # Retry same page succeeds: exactly one copy each, cursor only now advances.
    ok_page = PageAdapter([([_rec("WMS-A", 10), _rec("WMS-B", 20)], "2", False)])
    s1 = ing.pull("CON-WMS-01", ok_page, "inventory")
    assert (s1.raw_inserted, s1.raw_unchanged, s1.next_cursor) == (2, 0, "2")
    assert ing.get_cursor("CON-WMS-01", "inventory") == "2"
    assert _count_raw(m5_db) == 2

    # Replay of the already-received page is idempotent: no second copy/cursor jump.
    replay = ing.pull("CON-WMS-01", PageAdapter([([_rec("WMS-A", 10), _rec("WMS-B", 20)], "2", False)]), "inventory")
    assert (replay.raw_inserted, replay.raw_unchanged) == (0, 2)
    assert ing.get_cursor("CON-WMS-01", "inventory") == "2"
    assert _count_raw(m5_db) == 2

    # Adapter failure mid-request: cursor does not move past committed batch.
    failing = PageAdapter([RuntimeError("connection reset"), ([_rec("WMS-C", 30)], "3", False)])
    with pytest.raises(RuntimeError):
        ing.pull("CON-WMS-01", failing, "inventory")
    assert ing.get_cursor("CON-WMS-01", "inventory") == "2"
    assert _count_raw(m5_db) == 2

    # Retry same batch commits once.
    retry = ing.pull("CON-WMS-01", failing, "inventory")
    assert (retry.raw_inserted, retry.next_cursor) == (1, "3")
    assert ing.get_cursor("CON-WMS-01", "inventory") == "3"
    assert _count_raw(m5_db) == 3


def test_authorized_import_does_not_move_sync_cursor(m5_db):
    svc = ConnectorService(m5_db)
    svc.register("CON-WMS-01", T1, E1, "WMS", "WMS 沙箱", "http://127.0.0.1:8050")
    svc.set_authority(T1, E1, "inventory", "CON-WMS-01")
    ing = IngestionService(m5_db)
    first = ing.pull("CON-WMS-01", PageAdapter([([_rec("WMS-A", 10)], "7", False)]), "inventory")
    assert first.next_cursor == "7"

    row = json.dumps({
        "entity_type": "inventory", "external_id": "WMS-IMPORTED",
        "payload": {"warehouse_id": "WH-US-01", "on_hand_qty": 5, "in_transit_qty": 0, "reserved_qty": 0},
        "source_updated_at": "2026-12-28T10:00:00+08:00", "as_of": AS_OF,
    }).encode("utf-8") + b"\n"
    job = ImportService(m5_db).import_file("CON-WMS-01", "inventory", "manual.jsonl", row)
    assert job["status"] == "COMPLETED" and job["inserted_rows"] == 1
    assert ing.get_cursor("CON-WMS-01", "inventory") == "7"
    assert _count_raw(m5_db) == 2
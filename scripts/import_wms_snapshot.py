# -*- coding: utf-8 -*-
"""Import a read-only WMS snapshot into dev asa_supply (M16).

Reads WMS inventory/warehouses/inbound_batches/receipts through the local
sandbox connector and appends a new schema-2 inventory snapshot. It never
writes back to WMS and never mutates existing snapshots.

Run (sandbox on :8050):
    python scripts/import_wms_snapshot.py
    python scripts/import_wms_snapshot.py --as-of 2026-12-28T12:00:00+08:00
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
for p in (str(SCRIPTS_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _env  # noqa: E402
from app.connectors.registry import ConnectorRegistry  # noqa: E402
from services.supply.wms_snapshot import WmsSnapshotBuilder  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import WMS read-only facts as a new supply snapshot")
    parser.add_argument("--base-url", default=None, help="sandbox base URL (default ASA_SANDBOX_BASE_URL or http://127.0.0.1:8050)")
    parser.add_argument("--tenant", default="TNT-000001")
    parser.add_argument("--env", default="ENV-000001")
    parser.add_argument("--as-of", default=None, help="snapshot as_of (defaults to WMS record as_of)")
    args = parser.parse_args(argv)

    topology = _env.schema_topology()
    supply_db = topology["supply"]["name"]
    registry = ConnectorRegistry.build_default(base_url=args.base_url or "http://127.0.0.1:8050")
    info = WmsSnapshotBuilder(database=supply_db).build_snapshot(
        args.tenant,
        args.env,
        as_of=args.as_of,
        adapter=registry.get("WMS"),
    )
    print(
        f"IMPORT WMS SNAPSHOT OK ({supply_db}): snapshot={info['snapshot_version']} "
        f"schema={info['snapshot_schema']} items={info['item_count']} "
        f"batches={info['batch_count']} receipts={info['receipt_count']} hash={info['snapshot_hash'][:12]}…"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# -*- coding: utf-8 -*-
"""CLI: build snapshot graph projections into Neo4j and record graph_projections."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.graph.config import Neo4jConfig  # noqa: E402
from app.graph.projection import build_projection, ensure_indexes, projection_status  # noqa: E402
from scripts._env import load_env  # noqa: E402

DEFAULT_SNAPSHOTS = ("SNP-000001", "SNP-000002")


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description="Build ASA snapshot graph projection")
    parser.add_argument("--snapshot-id", action="append", dest="snapshot_ids")
    parser.add_argument("--database", default=None, help="Intel database name; *_test derives supply/trade test DBs")
    parser.add_argument("--all", action="store_true", help="Build default dev/test snapshots")
    args = parser.parse_args()
    snapshots = args.snapshot_ids or list(DEFAULT_SNAPSHOTS)
    cfg = Neo4jConfig.from_env()
    if args.all and not args.database:
        targets = [None, "asa_intel_test"]
    else:
        targets = [args.database]
    for db in targets:
        ensure_indexes(config=cfg)
        for sid in snapshots:
            res = build_projection(sid, database=db, config=cfg)
            print(
                f"GRAPH PROJECTION OK: db={db or 'dev'} snapshot={res['snapshot_id']} "
                f"status={res['status']} nodes={res['node_count']} edges={res['edge_count']} "
                f"hash={res['hash'][:12]} labels={res['label_counts']}"
            )
            assert projection_status(sid, database=db)["status"] == "READY"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
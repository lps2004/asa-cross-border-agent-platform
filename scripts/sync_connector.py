# -*- coding: utf-8 -*-
"""Run a configured connector pull from the CLI (sandbox or vendor_rest by adapter_type).

Examples:
  python scripts/sync_connector.py CON-VOMS-01 orders --limit 50
  python scripts/sync_connector.py CON-OMS-01 orders --database asa_intel_test
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._env import load_env  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Pull one configured connector/data domain through the adapter factory")
    parser.add_argument("connector_id")
    parser.add_argument("domain", choices=["orders", "inventory", "warehouses"])
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--database", default=None, help="intel database override (e.g. asa_intel_test)")
    args = parser.parse_args()

    load_env()
    from app.ingestion.service import IngestionService

    result = IngestionService(args.database).pull_configured(args.connector_id, args.domain, limit=args.limit)
    payload = asdict(result) if hasattr(result, "__dataclass_fields__") else dict(result)
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
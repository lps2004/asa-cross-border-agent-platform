# -*- coding: utf-8 -*-
"""Dispatch due outbox events once (cron/CLI friendly).

Run:
    python scripts/outbox_dispatch.py --once
    python scripts/outbox_dispatch.py --stats

Environment:
    ASA_OUTBOX_WEBHOOK_URL      target endpoint (empty => configured=false, no-op)
    ASA_OUTBOX_WEBHOOK_SECRET   HMAC-SHA256 signing secret
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.infrastructure.outbox import OutboxDispatcher, outbox_stats  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="ASA transactional outbox dispatcher")
    parser.add_argument("--once", action="store_true", help="dispatch one due batch")
    parser.add_argument("--stats", action="store_true", help="print outbox status counts")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--database", default=None)
    args = parser.parse_args()
    if args.stats:
        print(json.dumps(outbox_stats(args.database), ensure_ascii=False, sort_keys=True))
        return 0
    dispatcher = OutboxDispatcher(args.database)
    summary = dispatcher.dispatch_once(limit=args.limit)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

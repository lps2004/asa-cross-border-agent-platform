# -*- coding: utf-8 -*-
"""Read-only invariant check CLI.

Usage:
    python scripts/check_invariants.py --env dev
    python scripts/check_invariants.py --env test
    python scripts/check_invariants.py --env all

Exit code 0 only when every requested environment is clean.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.quality.invariants import check_invariants, render_report  # noqa: E402
from scripts._env import load_env  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check ASA database invariants (read-only)")
    parser.add_argument("--env", choices=["dev", "test", "all"], default="dev")
    args = parser.parse_args(argv)
    load_env()
    targets = ["dev", "test"] if args.env == "all" else [args.env]
    failed = False
    for env in targets:
        report = check_invariants(env=env)
        print(render_report(report))
        if not report.ok:
            failed = True
    if failed:
        print("INVARIANTS FAILED")
        return 1
    print("OK: invariants clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# -*- coding: utf-8 -*-
"""Run the local sandbox on 127.0.0.1:8050 (dev only)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn

from services.sandbox.app import app


def main() -> None:
    host = os.environ.get("ASA_SANDBOX_HOST", "127.0.0.1")
    port = int(os.environ.get("ASA_SANDBOX_PORT", "8050"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
# -*- coding: utf-8 -*-
"""Run the reference external vendor gateway locally on :8051."""
from __future__ import annotations

import os

import uvicorn


def main() -> int:
    port = int(os.environ.get("ASA_VENDOR_GATEWAY_PORT", "8051"))
    uvicorn.run("services.vendor_gateway.app:app", host="127.0.0.1", port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
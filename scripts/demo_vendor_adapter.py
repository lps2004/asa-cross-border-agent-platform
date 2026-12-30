# -*- coding: utf-8 -*-
"""Live HTTP demo: real-protocol VendorRestAdapter against the reference vendor gateway.

This does not touch the database or the sandbox. It starts `services.vendor_gateway`
on 127.0.0.1:8051 if it is not already listening, then exercises:
  test_connection -> OMS orders cursor pagination -> WMS inventory ->
  idempotent refund write + receipt query -> webhook HMAC verification.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

T1, E1 = "TNT-000001", "ENV-000001"


def _reachable(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8051")
    parser.add_argument("--keep-gateway", action="store_true", help="leave a gateway started by this script running")
    args = parser.parse_args()

    from scripts._env import load_env

    load_env()
    api_key = os.environ.get("ASA_VENDOR_API_KEY", "vendor-dev-api-key")
    proc: subprocess.Popen | None = None
    gateway_url = args.base_url.rstrip("/")
    if not _reachable(gateway_url):
        host_port = gateway_url.split("://", 1)[-1].split("/", 1)[0]
        host, _, port_s = host_port.partition(":")
        if _port_open(host or "127.0.0.1", int(port_s or "80")):
            raise SystemExit(f"{gateway_url} is occupied by a non-vendor service")
        env = {**os.environ, "ASA_VENDOR_API_KEY": api_key}
        proc = subprocess.Popen(
            [sys.executable, "-m", "services.vendor_gateway.run"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        )
        for _ in range(50):
            if _reachable(gateway_url):
                break
            time.sleep(0.2)
        else:
            proc.terminate()
            raise SystemExit("vendor gateway failed to start")
    try:
        from app.connectors.vendors import VendorRestAdapter

        oms = VendorRestAdapter("OMS", gateway_url, api_key, webhook_secret="vendor-demo-webhook-secret")
        wms = VendorRestAdapter("WMS", gateway_url, api_key)
        probe = oms.test_connection(T1, E1)
        page1 = oms.pull_incremental(T1, E1, "orders", limit=2)
        page2 = oms.pull_incremental(T1, E1, "orders", cursor=page1.next_cursor, limit=2)
        stock = wms.pull_incremental(T1, E1, "inventory", limit=10)
        payload = {
            "change_id": "CHG-VENDOR-DEMO-1", "order_id": "VO-1001",
            "amount_cents": 12850, "reason": "demo refund",
        }
        write1 = oms.write_action(T1, E1, "refund", payload)
        write2 = oms.write_action(T1, E1, "refund", payload)
        receipt = oms.query_receipt(T1, E1, "CHG-VENDOR-DEMO-1")
        body = json.dumps({"entity_type": "order", "external_id": "VO-1001", "payload": {"status": "REFUNDED"}}).encode()
        ts = str(int(time.time()))
        sig = hmac.new(b"vendor-demo-webhook-secret", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
        wh = oms.webhook_verify(T1, E1, {"X-Vendor-Timestamp": ts, "X-Vendor-Signature": sig, "X-Vendor-Event-Id": "EV-DEMO-1"}, body)
        summary = {
            "test_connection": probe["ok"],
            "orders_round_1": [r.external_id for r in page1.records],
            "orders_round_2": [r.external_id for r in page2.records],
            "orders_more": {"round_1": page1.has_more, "round_2": page2.has_more},
            "wms_inventory_records": len(stock.records),
            "refund_first": {"state": write1["state"], "refund_id": write1["receipt"]["refund_id"]},
            "refund_replay_same_receipt": write2["receipt"]["refund_id"] == write1["receipt"]["refund_id"],
            "receipt_query_state": receipt["state"],
            "webhook_verified": wh["ok"] and wh["event_id"] == "EV-DEMO-1",
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        assert all([
            summary["test_connection"], summary["orders_round_1"] == ["VO-1001", "VO-1002"],
            summary["orders_round_2"] == ["VO-1003"], summary["orders_more"]["round_1"] is True,
            summary["orders_more"]["round_2"] is False, summary["wms_inventory_records"] == 3,
            summary["refund_first"]["state"] == "SUCCEEDED", summary["refund_replay_same_receipt"],
            summary["receipt_query_state"] == "SUCCEEDED", summary["webhook_verified"],
        ])
        print("VENDOR ADAPTER LIVE DEMO OK")
        return 0
    finally:
        if proc is not None and not args.keep_gateway:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
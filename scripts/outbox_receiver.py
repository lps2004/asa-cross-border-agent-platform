# -*- coding: utf-8 -*-
"""Local outbox webhook receiver reference implementation (synthetic/demo only).

Run:
    python scripts/outbox_receiver.py --port 8052 --secret asa-outbox-dev-secret
Then configure:
    ASA_OUTBOX_WEBHOOK_URL=http://127.0.0.1:8052/webhook
    python scripts/outbox_dispatch.py --once

Verifies X-ASA-Signature (HMAC-SHA256 over raw body), deduplicates by event_id and
appends accepted events to an optional JSONL inbox file.  This is not an external
ERP/OMS integration; it is a local reference endpoint for the outbox mechanism.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.infrastructure.outbox import SIGNATURE_HEADER, sign_body  # noqa: E402


class Inbox:
    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = log_path
        self.seen: set[str] = set()
        self.events: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def accept(self, event_id: str, body: bytes, payload: dict[str, Any]) -> bool:
        with self.lock:
            if event_id in self.seen:
                return True
            self.seen.add(event_id)
            record = {"event_id": event_id, "payload": payload, "bytes": len(body)}
            self.events.append(record)
            if self.log_path is not None:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            return False


class ReceiverServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], secret: str, inbox: Inbox):
        self.secret = secret
        self.inbox = inbox
        super().__init__(address, ReceiverHandler)


class ReceiverHandler(BaseHTTPRequestHandler):
    server: ReceiverServer

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - quiet test output
        return

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._json(200, {"status": "ok", "received": len(self.server.inbox.seen)})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/webhook":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 1_048_576:
            self._json(400, {"error": "invalid body size"})
            return
        body = self.rfile.read(length)
        provided = self.headers.get(SIGNATURE_HEADER) or ""
        expected = sign_body(body, self.server.secret)
        if not hmac.compare_digest(provided, expected):
            self._json(401, {"error": "invalid signature"})
            return
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "invalid json"})
            return
        event_id = str(payload.get("event_id") or "")
        if not event_id:
            self._json(400, {"error": "missing event_id"})
            return
        duplicate = self.server.inbox.accept(event_id, body, payload)
        self._json(200, {"received": True, "duplicate": duplicate, "event_id": event_id})


def create_server(host: str, port: int, secret: str, log_path: Path | None = None) -> ReceiverServer:
    return ReceiverServer((host, int(port)), secret, Inbox(log_path=log_path))


def main() -> int:
    parser = argparse.ArgumentParser(description="ASA local outbox webhook receiver")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8052)
    parser.add_argument("--secret", default="asa-outbox-dev-secret")
    parser.add_argument("--inbox", default="")
    args = parser.parse_args()
    log_path = Path(args.inbox) if args.inbox else None
    server = create_server(args.host, args.port, args.secret, log_path)
    print(f"outbox receiver listening on http://{args.host}:{args.port}/webhook")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

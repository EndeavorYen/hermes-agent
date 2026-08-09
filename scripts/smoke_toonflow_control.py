"""Offline-only ToonFlow extension smoke; never contacts a provider."""

from __future__ import annotations

import argparse
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fake-server", action="store_true")
    parser.add_argument("--no-spend", action="store_true")
    args = parser.parse_args()
    if not (args.fake_server and args.no_spend):
        parser.error("this smoke requires --fake-server --no-spend")
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"running"}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_port}/status", timeout=2) as response:
            status = json.loads(response.read()) ["status"]
        from plugins.toonflow_control.monitor import ContinuationStore
        path = Path(tempfile.mkdtemp(prefix="toonflow-smoke-")) / "state.json"
        store = ContinuationStore(path)
        store.record("fake-run", status)
        print(json.dumps({"success": True, **store.resume("fake-run"), "no_spend": True}))
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

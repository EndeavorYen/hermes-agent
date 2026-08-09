"""Offline-only ToonFlow extension smoke; never contacts a provider."""

from __future__ import annotations

import argparse
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch


def _payload(result: str | dict[str, Any]) -> dict[str, Any]:
    return json.loads(result) if isinstance(result, str) else result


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
        # Exercise the shipped manifest discovery and registry dispatch, not
        # the plugin's private continuation helpers directly.
        import hermes_cli.plugins as plugins
        from tools.registry import registry

        with patch.object(plugins, "_get_enabled_plugins", return_value={"toonflow-control"}):
            manager = plugins.PluginManager()
            manager.discover_and_load()
            path = Path(tempfile.mkdtemp(prefix="toonflow-smoke-")) / "state.json"
            observed = _payload(registry.dispatch("toonflow_run_status", {
                "run_id": "fake-run",
                "state_path": str(path),
                "monitor_url": f"http://127.0.0.1:{server.server_port}/status",
                "no_spend": True,
            }))
            # The second dispatch creates a fresh continuation store in the
            # registered handler and therefore proves durable resume semantics.
            resumed = _payload(registry.dispatch("toonflow_run_status", {
                "run_id": "fake-run", "state_path": str(path), "no_spend": True,
            }))
        print(json.dumps({
            **resumed,
            "plugin_discovered": manager._plugins["toonflow-control"].enabled,
            "resumed_after_restart": resumed == observed,
        }))
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

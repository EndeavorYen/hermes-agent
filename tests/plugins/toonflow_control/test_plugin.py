from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def test_plugin_registers_control_surface_without_gateway() -> None:
    from plugins.toonflow_control import register

    registered: list[str] = []
    class Context:
        def register_tool(self, *, name: str, **_kwargs: object) -> None:
            registered.append(name)
    register(Context())
    assert registered == ["toonflow_capabilities", "toonflow_run_status"]


def test_durable_monitor_persists_and_resumes_continuation(tmp_path) -> None:
    from plugins.toonflow_control.monitor import ContinuationStore

    store = ContinuationStore(tmp_path / "continuations.json")
    store.record("run-1", "running")
    assert store.resume("run-1") == {"run_id": "run-1", "status": "running", "continuation": True}


def test_registered_status_tool_polls_loopback_and_resumes_from_fresh_store(monkeypatch, tmp_path) -> None:
    import hermes_cli.plugins as plugins
    from tools.registry import registry

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"running"}')

    monkeypatch.setattr(plugins, "_get_enabled_plugins", lambda: {"toonflow-control"})
    manager = plugins.PluginManager()
    manager.discover_and_load()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        state_path = tmp_path / "continuation.json"
        observed = json.loads(registry.dispatch("toonflow_run_status", {
            "run_id": "run-1",
            "state_path": str(state_path),
            "monitor_url": f"http://127.0.0.1:{server.server_port}/status",
            "no_spend": True,
        }))
        resumed = json.loads(registry.dispatch("toonflow_run_status", {
            "run_id": "run-1", "state_path": str(state_path), "no_spend": True,
        }))
    finally:
        server.shutdown()

    assert manager._plugins["toonflow-control"].enabled is True
    assert observed == {"success": True, "run_id": "run-1", "status": "running", "continuation": True, "no_spend": True}
    assert resumed == observed

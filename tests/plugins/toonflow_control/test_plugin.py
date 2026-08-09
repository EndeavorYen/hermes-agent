from __future__ import annotations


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

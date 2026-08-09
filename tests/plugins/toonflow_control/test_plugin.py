from __future__ import annotations


def test_plugin_registers_control_surface_without_gateway() -> None:
    from plugins.toonflow_control import register

    registered: list[str] = []
    class Context:
        def register_tool(self, *, name: str, **_kwargs: object) -> None:
            registered.append(name)
    register(Context())
    assert registered == ["toonflow_capabilities", "toonflow_run_status"]

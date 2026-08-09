from __future__ import annotations


def test_plugin_manager_discovers_and_registers_task9_manifests(monkeypatch) -> None:
    import hermes_cli.plugins as plugins
    from tools.registry import registry

    monkeypatch.setattr(plugins, "_get_enabled_plugins", lambda: {"story-video", "toonflow-control"})
    manager = plugins.PluginManager()
    manager.discover_and_load()
    assert manager._plugins["story-video"].enabled is True
    assert manager._plugins["toonflow-control"].enabled is True
    assert registry.get_entry("story_video_control") is not None
    assert registry.get_entry("toonflow_run_status") is not None

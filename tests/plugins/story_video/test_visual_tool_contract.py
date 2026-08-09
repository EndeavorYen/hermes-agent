from __future__ import annotations


def test_selected_shots_call_registered_visual_tool_once_each() -> None:
    from plugins.story_video import request_selected_keyframes

    calls: list[dict[str, str]] = []
    output = request_selected_keyframes(
        [{"shot_id": "a", "selected_source": "a.png"}],
        lambda item: calls.append(item) or {"success": True},
    )

    assert calls == [{"shot_id": "a", "selected_source": "a.png"}]
    assert output == [{"success": True}]


def test_story_plugin_registers_real_control_tool_with_synthetic_release_contract() -> None:
    from tools.registry import registry
    calls = []
    registry.register("task9_story_visual", "task9", {"name": "task9_story_visual"}, lambda args, **_kw: calls.append(args) or {"artifact": args["selected_source"], "success": True}, requires_env=[])
    from plugins.story_video import register

    entries = {}
    class Context:
        def register_tool(self, *, name, handler, **_kwargs):
            entries[name] = handler
    register(Context())
    payload = entries["story_video_control"]({"shots": [{"shot_id": "s1", "selected_source": "still.png"}], "visual_tool": "task9_story_visual", "narration": "n", "voice_profile": "v", "render_mode": "draft"})
    assert payload["release_evidence"]["selected_current"] is True
    assert payload["speech_alignment"]["status"] == "aligned"
    assert payload["release_evidence"]["delivery"][0]["source"] == "still.png"
    assert calls == [{"shot_id": "s1", "selected_source": "still.png"}]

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
    payload = entries["story_video_control"]({"shots": [{"shot_id": "s1", "selected_source": "still.png"}, {"shot_id": "s2", "selected_source": "next.png"}], "visual_tool": "task9_story_visual", "narration": "n", "voice_profile": "v", "render_mode": "draft"})
    assert payload["release_evidence"]["selected_current"] is True
    assert payload["speech_alignment"]["status"] == "aligned"
    assert [item["source"] for item in payload["release_evidence"]["delivery"]] == ["still.png", "next.png"]
    assert calls == [{"shot_id": "s1", "selected_source": "still.png"}, {"shot_id": "s2", "selected_source": "next.png"}]


def test_story_pipeline_blocks_release_and_plans_repair_when_qc_fails() -> None:
    from plugins.story_video import story_video_control

    result = story_video_control({"shots": [{"shot_id": "s1", "selected_source": "still.png", "duration": 4}], "speech_duration": 7, "editorial_score": 0.2, "visual_score": 0.9, "quality_threshold": 0.8})
    assert result["speech_alignment"]["status"] == "misaligned"
    assert result["repair_plan"] == [{"shot_id": "s1", "reason": "editorial_qc"}]
    assert result["release_evidence"]["selected_current"] is False


def test_story_pipeline_rejects_a_plan_without_selected_shots() -> None:
    from plugins.story_video import story_video_control

    result = story_video_control({"shots": [{"shot_id": "s1"}]})

    assert result == {
        "status": "unavailable", "reason": "selected shot_id and selected_source required",
        "release_evidence": {"selected_current": False, "delivery": []},
    }

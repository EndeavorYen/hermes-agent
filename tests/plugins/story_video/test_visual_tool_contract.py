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

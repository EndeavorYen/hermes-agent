from __future__ import annotations

import json


def _shot() -> dict[str, object]:
    return {
        "shot_id": "s1",
        "selected_source": "seed.png",
        "text": "one two three four five",
        "target_duration": 2.0,
        "voice_profile": "narrator",
        "render_mode": "image_first",
        "current_run": "run-current",
    }


def test_story_video_rejects_direct_provider_arguments_without_registered_tool() -> None:
    from plugins.story_video import story_video_control

    result = story_video_control(
        {
            "shots": [_shot()],
            "provider": "must-not-dispatch-directly",
            "provider_result": {
                "artifact": "caller-shaped.png",
                "selected": True,
            },
        }
    )

    assert result == {
        "status": "unavailable",
        "reason": "registered visual tool required",
        "release_evidence": {"selected_current": False, "delivery": []},
    }


def test_story_video_blocks_release_when_registered_provider_is_unavailable() -> None:
    from plugins.story_video import story_video_control
    from tools.registry import registry

    registry.register(
        "task9_unavailable_story_visual",
        "task9",
        {"name": "task9_unavailable_story_visual"},
        lambda _args, **_kw: json.dumps(
            {
                "success": False,
                "provider_health": {"available": False, "reason": "setup_required"},
            }
        ),
        requires_env=[],
    )

    result = story_video_control(
        {
            "shots": [_shot()],
            "visual_tool": "task9_unavailable_story_visual",
        }
    )

    assert result["visual_qc"]["status"] == "fail"
    assert result["visual_qc"]["shots"][0]["issues"] == ["provider_unavailable"]
    assert result["visual_qc"]["shots"][0]["actual_output"]["provider_health"] == {
        "available": False,
        "reason": "setup_required",
    }
    assert result["release_evidence"] == {
        "selected_current": False,
        "delivery": [],
    }

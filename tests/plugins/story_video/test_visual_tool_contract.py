from __future__ import annotations

import json


def _shot(
    shot_id: str,
    *,
    text: str = "one two three four five",
    target_duration: float = 2.0,
    current_run: str = "run-current",
) -> dict[str, object]:
    return {
        "shot_id": shot_id,
        "selected_source": f"{shot_id}-seed.png",
        "text": text,
        "target_duration": target_duration,
        "voice_profile": "narrator",
        "render_mode": "image_first",
        "current_run": current_run,
    }


def _visual(
    shot_id: str,
    *,
    run_stamp: str = "run-current",
    visual_score: float = 0.92,
    aesthetic_score: float = 0.91,
) -> dict[str, object]:
    return {
        "success": True,
        "artifact": f"{shot_id}-selected.png",
        "run_stamp": run_stamp,
        "width": 1600,
        "height": 900,
        "visual_score": visual_score,
        "aesthetic_score": aesthetic_score,
        "selected": True,
        "provider_health": {"available": True},
    }


def _register_visual(name: str, outputs: list[dict[str, object]]) -> list[dict[str, object]]:
    from tools.registry import registry

    calls: list[dict[str, object]] = []
    remaining = iter(outputs)
    registry.register(
        name,
        "task9",
        {"name": name},
        lambda args, **_kw: calls.append(dict(args)) or json.dumps(next(remaining)),
        requires_env=[],
    )
    return calls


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
    from plugins.story_video import register

    calls = _register_visual(
        "task9_story_visual",
        [_visual("s1"), _visual("s2")],
    )
    entries = {}
    class Context:
        def register_tool(self, *, name, handler, **_kwargs):
            entries[name] = handler
    register(Context())
    payload = entries["story_video_control"](
        {
            "shots": [_shot("s1"), _shot("s2")],
            "visual_tool": "task9_story_visual",
            "quality_threshold": 0.8,
            "alignment_tolerance": 0.1,
        }
    )

    assert payload["release_evidence"]["selected_current"] is True
    assert payload["speech_alignment"]["status"] == "aligned"
    assert payload["narration_manifest"]["total_duration"] == 4.0
    assert payload["narration_manifest"]["segments"] == [
        {
            "shot_id": "s1",
            "text": "one two three four five",
            "voice_profile": "narrator",
            "voice_rate_words_per_second": 2.5,
            "speech_units": 5,
            "duration": 2.0,
        },
        {
            "shot_id": "s2",
            "text": "one two three four five",
            "voice_profile": "narrator",
            "voice_rate_words_per_second": 2.5,
            "speech_units": 5,
            "duration": 2.0,
        },
    ]
    assert payload["render_manifest"]["shots"][0]["geometry"] == {
        "width": 1600,
        "height": 900,
    }
    assert payload["editorial_qc"]["status"] == "pass"
    assert payload["visual_qc"]["status"] == "pass"
    assert payload["editorial_qc"]["shots"][0]["plan"] == {
        "target_duration": 2.0,
        "voice_profile": "narrator",
        "render_mode": "image_first",
        "current_run": "run-current",
    }
    assert payload["editorial_qc"]["shots"][0]["narration"] == {
        "text": "one two three four five",
        "speech_units": 5,
        "duration": 2.0,
    }
    assert payload["visual_qc"]["shots"][0]["actual_output"] == {
        "artifact": "s1-selected.png",
        "run_stamp": "run-current",
        "width": 1600,
        "height": 900,
        "visual_score": 0.92,
        "aesthetic_score": 0.91,
        "selected": True,
        "provider_health": {"available": True},
    }
    assert payload["visual_qc"]["shots"][0]["current_run"] == "run-current"
    assert payload["visual_qc"]["shots"][0]["threshold"] == 0.8
    assert [item["source"] for item in payload["release_evidence"]["delivery"]] == [
        "s1-selected.png",
        "s2-selected.png",
    ]
    assert [call["shot_id"] for call in calls] == ["s1", "s2"]


def test_story_pipeline_computes_alignment_failure_and_blocks_release() -> None:
    from plugins.story_video import story_video_control

    _register_visual("task9_alignment_visual", [_visual("s1")])
    result = story_video_control(
        {
            "shots": [_shot("s1", target_duration=4.0)],
            "visual_tool": "task9_alignment_visual",
            "quality_threshold": 0.8,
            "alignment_tolerance": 0.25,
        }
    )

    assert result["speech_alignment"]["status"] == "misaligned"
    assert result["speech_alignment"]["target_duration"] == 4.0
    assert result["speech_alignment"]["narration_duration"] == 2.0
    assert result["repair_plan"] == [
        {"shot_id": "s1", "reason": "speech_alignment"}
    ]
    assert result["release_evidence"]["selected_current"] is False
    assert result["release_evidence"]["delivery"] == []


def test_story_pipeline_computes_visual_failure_for_low_or_stale_output() -> None:
    from plugins.story_video import story_video_control

    _register_visual(
        "task9_failed_visual",
        [
            _visual("low", visual_score=0.3),
            _visual("stale", run_stamp="run-old"),
        ],
    )
    result = story_video_control(
        {
            "shots": [_shot("low"), _shot("stale")],
            "visual_tool": "task9_failed_visual",
            "quality_threshold": 0.8,
            "alignment_tolerance": 0.1,
        }
    )

    assert result["visual_qc"]["status"] == "fail"
    assert [shot["issues"] for shot in result["visual_qc"]["shots"]] == [
        ["score_below_threshold"],
        ["stale_run"],
    ]
    assert result["visual_qc"]["shots"][0]["actual_output"]["visual_score"] == 0.3
    assert result["visual_qc"]["shots"][1]["actual_output"]["run_stamp"] == "run-old"
    assert result["visual_qc"]["shots"][1]["current_run"] == "run-current"
    assert all(shot["threshold"] == 0.8 for shot in result["visual_qc"]["shots"])
    assert result["repair_plan"] == [
        {"shot_id": "low", "reason": "visual_qc"},
        {"shot_id": "stale", "reason": "visual_qc"},
    ]
    assert result["release_evidence"] == {
        "selected_current": False,
        "delivery": [],
    }


def test_story_pipeline_computes_editorial_failure_from_missing_narration_fact() -> None:
    from plugins.story_video import story_video_control

    _register_visual("task9_editorial_visual", [_visual("s1")])
    shot = _shot("s1", text="")
    result = story_video_control(
        {"shots": [shot], "visual_tool": "task9_editorial_visual"}
    )

    assert result["editorial_qc"]["status"] == "fail"
    assert result["editorial_qc"]["shots"][0]["issues"] == ["missing_text"]
    assert result["editorial_qc"]["shots"][0]["narration"] == {
        "text": "",
        "speech_units": 0,
        "duration": 0.0,
    }
    assert result["repair_plan"] == [
        {"shot_id": "s1", "reason": "editorial_qc"}
    ]
    assert result["release_evidence"]["delivery"] == []


def test_story_pipeline_rejects_a_plan_without_selected_shots() -> None:
    from plugins.story_video import story_video_control

    result = story_video_control({"shots": [{"shot_id": "s1"}]})

    assert result == {
        "status": "unavailable", "reason": "selected shot_id and selected_source required",
        "release_evidence": {"selected_current": False, "delivery": []},
    }

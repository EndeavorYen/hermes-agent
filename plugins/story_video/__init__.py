"""Story-video integration through an injected registered visual tool only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
from typing import Any
from tools.registry import registry


def request_selected_keyframes(shots: Sequence[Mapping[str, Any]], visual_tool: Callable[[dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
    """Request exactly one keyframe per already-selected shot."""
    return [visual_tool({"shot_id": shot["shot_id"], "selected_source": shot["selected_source"]}) for shot in shots]


def story_video_control(args: dict[str, Any], **_kw: Any) -> dict[str, Any]:
    """Deterministic plugin contract; media execution stays in visual tools."""
    raw_shots = args.get("shots", [])
    if not isinstance(raw_shots, Sequence) or isinstance(raw_shots, (str, bytes)):
        raw_shots = []
    shots = [dict(shot) for shot in raw_shots if isinstance(shot, Mapping)]
    if not shots or any(
        not isinstance(shot.get("shot_id"), str) or not shot["shot_id"]
        or not isinstance(shot.get("selected_source"), str) or not shot["selected_source"]
        for shot in shots
    ):
        return {
            "status": "unavailable",
            "reason": "selected shot_id and selected_source required",
            "release_evidence": {"selected_current": False, "delivery": []},
        }
    visual_tool = args.get("visual_tool")
    visual_results: dict[str, dict[str, Any]] = {}
    if isinstance(visual_tool, str):
        for shot in shots:
            raw = registry.dispatch(visual_tool, {"shot_id": shot["shot_id"], "selected_source": shot["selected_source"]})
            result = json.loads(raw) if isinstance(raw, str) else raw
            visual_results[shot["shot_id"]] = dict(result) if isinstance(result, Mapping) else {}
    selected = [
        {
            "shot_id": shot["shot_id"],
            "source": visual_results.get(shot["shot_id"], {}).get("artifact", shot["selected_source"]),
            "run_stamp": visual_results.get(shot["shot_id"], {}).get("run_stamp"),
            "width": visual_results.get(shot["shot_id"], {}).get("width"),
            "height": visual_results.get(shot["shot_id"], {}).get("height"),
            "selected_current": True,
        }
        for shot in shots
    ]
    shot_duration = sum(float(shot.get("duration", 0)) for shot in shots)
    speech_duration = float(args.get("speech_duration", shot_duration))
    aligned = abs(shot_duration - speech_duration) <= 0.5
    threshold = float(args.get("quality_threshold", 0.8))
    editorial_pass = float(args.get("editorial_score", 1)) >= threshold
    visual_scores = [float(result.get("score", args.get("visual_score", 1))) for result in visual_results.values()]
    visual_pass = (min(visual_scores) if visual_scores else float(args.get("visual_score", 1))) >= threshold
    if not editorial_pass:
        repairs = [{"shot_id": shot["shot_id"], "reason": "editorial_qc"} for shot in shots]
    elif not visual_pass:
        repairs = [{"shot_id": shot["shot_id"], "reason": "visual_qc"} for shot in shots]
    else:
        repairs = []
    passed = aligned and editorial_pass and visual_pass
    return {"plan": {"shots": selected, "narration": args.get("narration", ""), "voice_profile": args.get("voice_profile", ""), "render_mode": args.get("render_mode", "draft")}, "speech_alignment": {"status": "aligned" if aligned else "misaligned", "shot_duration": shot_duration, "speech_duration": speech_duration}, "repair_plan": repairs, "editorial_qc": {"status": "pass" if editorial_pass else "fail"}, "visual_qc": {"status": "pass" if visual_pass else "fail"}, "release_evidence": {"selected_current": passed, "delivery": selected if passed else []}}


def register(ctx: Any) -> None:
    ctx.register_tool(name="story_video_control", toolset="story_video", schema={"name": "story_video_control", "parameters": {"type": "object"}}, handler=story_video_control)


registry.register("story_video_control", "story_video", {"name": "story_video_control", "parameters": {"type": "object"}}, story_video_control, requires_env=[])

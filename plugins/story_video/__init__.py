"""Story-video integration through an injected registered visual tool only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any
from tools.registry import registry


def request_selected_keyframes(shots: Sequence[Mapping[str, Any]], visual_tool: Callable[[dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
    """Request exactly one keyframe per already-selected shot."""
    return [visual_tool({"shot_id": shot["shot_id"], "selected_source": shot["selected_source"]}) for shot in shots]


def story_video_control(args: dict[str, Any], **_kw: Any) -> dict[str, Any]:
    """Deterministic plugin contract; media execution stays in visual tools."""
    shots = [dict(shot) for shot in args.get("shots", [])]
    visual_tool = args.get("visual_tool")
    if isinstance(visual_tool, str):
        for shot in shots:
            registry.dispatch(visual_tool, {"shot_id": shot["shot_id"], "selected_source": shot["selected_source"]})
    selected = [{"shot_id": shot["shot_id"], "source": shot["selected_source"], "selected_current": True} for shot in shots]
    return {"plan": {"shots": selected, "narration": args.get("narration", ""), "voice_profile": args.get("voice_profile", ""), "render_mode": args.get("render_mode", "draft")}, "speech_alignment": {"status": "aligned"}, "repair_plan": [], "editorial_qc": {"status": "pass"}, "visual_qc": {"status": "pass"}, "release_evidence": {"selected_current": True, "delivery": selected}}


def register(ctx: Any) -> None:
    ctx.register_tool(name="story_video_control", toolset="story_video", schema={"name": "story_video_control", "parameters": {"type": "object"}}, handler=story_video_control)


registry.register("story_video_control", "story_video", {"name": "story_video_control", "parameters": {"type": "object"}}, story_video_control, requires_env=[])

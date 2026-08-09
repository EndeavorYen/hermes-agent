"""Story-video planning and QC through registered visual tools only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
import math
import re
from typing import Any

from tools.registry import registry


_DEFAULT_QUALITY_THRESHOLD = 0.8
_DEFAULT_ALIGNMENT_TOLERANCE = 0.5
_VOICE_RATES = {
    "narrator_slow": 2.0,
    "narrator": 2.5,
    "narrator_fast": 3.0,
}
_SPEECH_UNIT_RE = re.compile(
    r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*|"
    r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]"
)


def request_selected_keyframes(
    shots: Sequence[Mapping[str, Any]],
    visual_tool: Callable[[dict[str, Any]], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Request exactly one keyframe per already-selected shot."""
    return [visual_tool(dict(shot)) for shot in shots]


def _finite_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 and number == _finite_float(value, -1) else None


def _voice_rate(profile: str) -> float:
    return _VOICE_RATES.get(profile.strip().lower(), _VOICE_RATES["narrator"])


def _narration_segment(shot: Mapping[str, Any]) -> dict[str, Any]:
    text = str(shot.get("text") or "").strip()
    profile = str(shot.get("voice_profile") or "").strip()
    rate = _voice_rate(profile)
    units = len(_SPEECH_UNIT_RE.findall(text))
    return {
        "shot_id": shot["shot_id"],
        "text": text,
        "voice_profile": profile,
        "voice_rate_words_per_second": rate,
        "speech_units": units,
        "duration": round(units / rate, 3),
    }


def _decode_visual_result(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "invalid registered visual result"}
        return dict(decoded) if isinstance(decoded, Mapping) else {
            "error": "invalid registered visual result"
        }
    return dict(raw) if isinstance(raw, Mapping) else {
        "error": "invalid registered visual result"
    }


def _normalized_visual_source(
    shot: Mapping[str, Any], result: Mapping[str, Any]
) -> dict[str, Any]:
    selected_payload = result.get("selected")
    source = dict(selected_payload) if isinstance(selected_payload, Mapping) else dict(result)
    image_delivery = next(
        (
            item
            for item in result.get("delivery_manifest", [])
            if isinstance(item, Mapping) and item.get("kind") == "image"
        ),
        {},
    )
    geometry = image_delivery.get("geometry", {})
    if not isinstance(geometry, Mapping):
        geometry = {}
    provider_health = result.get("provider_health", source.get("provider_health", {}))
    if not isinstance(provider_health, Mapping):
        provider_health = {}
    artifact = source.get("artifact", image_delivery.get("artifact"))
    run_stamp = source.get("run_stamp", image_delivery.get("run_stamp"))
    width = _positive_int(source.get("width", geometry.get("width")))
    height = _positive_int(source.get("height", geometry.get("height")))
    score = source.get("score", result.get("score"))
    visual_score = _finite_float(source.get("visual_score", score), -1.0)
    aesthetic_review = result.get("aesthetic_review", {})
    if not isinstance(aesthetic_review, Mapping):
        aesthetic_review = {}
    aesthetic_score = _finite_float(
        source.get(
            "aesthetic_score",
            result.get("aesthetic_score", aesthetic_review.get("score", score)),
        ),
        -1.0,
    )
    if isinstance(selected_payload, Mapping):
        selected = result.get("status") == "selected"
    else:
        selected = bool(result.get("selected", result.get("selected_current", False)))
    selected = selected or bool(image_delivery.get("selected_current", False))
    return {
        "shot_id": shot["shot_id"],
        "artifact": artifact if isinstance(artifact, str) and artifact else None,
        "run_stamp": run_stamp if isinstance(run_stamp, str) and run_stamp else None,
        "width": width,
        "height": height,
        "visual_score": visual_score,
        "aesthetic_score": aesthetic_score,
        "selected": selected,
        "provider_health": dict(provider_health),
        "success": result.get("success", not bool(result.get("error"))) is not False,
    }


def _unavailable(reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "reason": reason,
        "release_evidence": {"selected_current": False, "delivery": []},
    }


def story_video_control(args: dict[str, Any], **_kw: Any) -> dict[str, Any]:
    """Compute deterministic production manifests and fail-closed release gates."""
    raw_shots = args.get("shots", [])
    if not isinstance(raw_shots, Sequence) or isinstance(raw_shots, (str, bytes)):
        raw_shots = []
    shots = [dict(shot) for shot in raw_shots if isinstance(shot, Mapping)]
    if not shots or any(
        not isinstance(shot.get("shot_id"), str)
        or not shot["shot_id"]
        or not isinstance(shot.get("selected_source"), str)
        or not shot["selected_source"]
        for shot in shots
    ):
        return _unavailable("selected shot_id and selected_source required")

    visual_tool = args.get("visual_tool")
    if not isinstance(visual_tool, str) or registry.get_entry(visual_tool) is None:
        return _unavailable("registered visual tool required")

    global_text = str(args.get("narration") or "")
    global_voice = str(args.get("voice_profile") or "")
    global_render = str(args.get("render_mode") or "")
    global_run = str(args.get("current_run") or args.get("run_stamp") or "")
    shot_facts: list[dict[str, Any]] = [
        {
            "shot_id": shot["shot_id"],
            "selected_source": shot["selected_source"],
            "text": str(shot.get("text", global_text) or "").strip(),
            "target_duration": _finite_float(
                shot.get("target_duration", shot.get("duration")), 0.0
            ),
            "voice_profile": str(
                shot.get("voice_profile", global_voice) or ""
            ).strip(),
            "render_mode": str(shot.get("render_mode", global_render) or "").strip(),
            "current_run": str(shot.get("current_run", global_run) or "").strip(),
        }
        for shot in shots
    ]

    visual_results = request_selected_keyframes(
        shot_facts,
        lambda request: _decode_visual_result(registry.dispatch(visual_tool, request)),
    )
    source_manifest = [
        _normalized_visual_source(shot, result)
        for shot, result in zip(shot_facts, visual_results)
    ]
    sources_by_shot = {source["shot_id"]: source for source in source_manifest}

    narration_segments = [_narration_segment(shot) for shot in shot_facts]
    narration_by_shot = {
        segment["shot_id"]: segment for segment in narration_segments
    }
    narration_duration = round(
        sum(segment["duration"] for segment in narration_segments), 3
    )
    target_duration = round(
        sum(shot["target_duration"] for shot in shot_facts), 3
    )
    tolerance = max(
        0.0,
        _finite_float(
            args.get("alignment_tolerance"), _DEFAULT_ALIGNMENT_TOLERANCE
        ),
    )
    threshold = _finite_float(
        args.get("quality_threshold"), _DEFAULT_QUALITY_THRESHOLD
    )
    if not 0.0 <= threshold <= 1.0:
        threshold = _DEFAULT_QUALITY_THRESHOLD

    editorial_shots: list[dict[str, Any]] = []
    alignment_shots: list[dict[str, Any]] = []
    visual_shots: list[dict[str, Any]] = []
    for shot in shot_facts:
        segment = narration_by_shot[shot["shot_id"]]
        editorial_issues: list[str] = []
        if not shot["text"]:
            editorial_issues.append("missing_text")
        if shot["target_duration"] <= 0:
            editorial_issues.append("invalid_target_duration")
        if not shot["voice_profile"]:
            editorial_issues.append("missing_voice_profile")
        if not shot["render_mode"]:
            editorial_issues.append("missing_render_mode")
        if not shot["current_run"]:
            editorial_issues.append("missing_current_run")
        editorial_shots.append(
            {
                "shot_id": shot["shot_id"],
                "status": "fail" if editorial_issues else "pass",
                "issues": editorial_issues,
                "plan": {
                    "target_duration": shot["target_duration"],
                    "voice_profile": shot["voice_profile"],
                    "render_mode": shot["render_mode"],
                    "current_run": shot["current_run"],
                },
                "narration": {
                    "text": segment["text"],
                    "speech_units": segment["speech_units"],
                    "duration": segment["duration"],
                },
            }
        )

        delta = round(abs(shot["target_duration"] - segment["duration"]), 3)
        alignment_shots.append(
            {
                "shot_id": shot["shot_id"],
                "status": "aligned" if delta <= tolerance else "misaligned",
                "target_duration": shot["target_duration"],
                "narration_duration": segment["duration"],
                "delta": delta,
            }
        )

        source = sources_by_shot[shot["shot_id"]]
        provider_available = source["provider_health"].get("available", True) is not False
        visual_issues: list[str] = []
        if not provider_available:
            visual_issues.append("provider_unavailable")
        else:
            if not source["success"]:
                visual_issues.append("provider_failure")
            if source["artifact"] is None:
                visual_issues.append("missing_artifact")
            if source["run_stamp"] != shot["current_run"]:
                visual_issues.append("stale_run")
            if source["width"] is None or source["height"] is None:
                visual_issues.append("invalid_geometry")
            if source["visual_score"] < 0 or source["aesthetic_score"] < 0:
                visual_issues.append("missing_score")
            elif min(source["visual_score"], source["aesthetic_score"]) < threshold:
                visual_issues.append("score_below_threshold")
            if not source["selected"]:
                visual_issues.append("not_selected")
        visual_shots.append(
            {
                "shot_id": shot["shot_id"],
                "status": "fail" if visual_issues else "pass",
                "issues": visual_issues,
                "actual_output": {
                    "artifact": source["artifact"],
                    "run_stamp": source["run_stamp"],
                    "width": source["width"],
                    "height": source["height"],
                    "visual_score": source["visual_score"],
                    "aesthetic_score": source["aesthetic_score"],
                    "selected": source["selected"],
                    "provider_health": source["provider_health"],
                },
                "current_run": shot["current_run"],
                "threshold": threshold,
            }
        )

    editorial_pass = all(shot["status"] == "pass" for shot in editorial_shots)
    aligned = all(shot["status"] == "aligned" for shot in alignment_shots)
    visual_pass = all(shot["status"] == "pass" for shot in visual_shots)

    shot_manifest: list[dict[str, Any]] = [
        {
            **shot,
            "source": sources_by_shot[shot["shot_id"]]["artifact"],
            "source_run_stamp": sources_by_shot[shot["shot_id"]]["run_stamp"],
            "geometry": {
                "width": sources_by_shot[shot["shot_id"]]["width"],
                "height": sources_by_shot[shot["shot_id"]]["height"],
            },
            "selected_current": (
                sources_by_shot[shot["shot_id"]]["selected"]
                and sources_by_shot[shot["shot_id"]]["run_stamp"]
                == shot["current_run"]
            ),
        }
        for shot in shot_facts
    ]
    render_shots: list[dict[str, Any]] = [
        {
            "shot_id": shot["shot_id"],
            "source": shot["source"],
            "run_stamp": shot["source_run_stamp"],
            "geometry": shot["geometry"],
            "target_duration": shot["target_duration"],
            "render_mode": shot["render_mode"],
            "selected_current": shot["selected_current"],
        }
        for shot in shot_manifest
    ]

    repairs: list[dict[str, str]] = []
    for editorial, alignment, visual in zip(
        editorial_shots, alignment_shots, visual_shots
    ):
        if editorial["status"] == "fail":
            reason = "editorial_qc"
        elif alignment["status"] == "misaligned":
            reason = "speech_alignment"
        elif visual["status"] == "fail":
            reason = "visual_qc"
        else:
            continue
        repairs.append({"shot_id": editorial["shot_id"], "reason": reason})

    passed = editorial_pass and aligned and visual_pass
    delivery: list[dict[str, Any]] = [
        {
            "shot_id": shot["shot_id"],
            "source": shot["source"],
            "run_stamp": shot["source_run_stamp"],
            "width": shot["geometry"]["width"],
            "height": shot["geometry"]["height"],
            "geometry": shot["geometry"],
            "render_mode": shot["render_mode"],
            "target_duration": shot["target_duration"],
            "selected_current": True,
        }
        for shot in shot_manifest
    ] if passed else []

    voices = {shot["voice_profile"] for shot in shot_facts}
    modes = {shot["render_mode"] for shot in shot_facts}
    return {
        "plan": {
            "shots": shot_manifest,
            "narration": "\n".join(shot["text"] for shot in shot_facts),
            "voice_profile": next(iter(voices)) if len(voices) == 1 else "multiple",
            "render_mode": next(iter(modes)) if len(modes) == 1 else "mixed",
        },
        "source_manifest": source_manifest,
        "shot_manifest": shot_manifest,
        "narration_manifest": {
            "segments": narration_segments,
            "total_duration": narration_duration,
        },
        "render_manifest": {
            "shots": render_shots,
            "target_duration": target_duration,
        },
        "speech_alignment": {
            "status": "aligned" if aligned else "misaligned",
            "target_duration": target_duration,
            "narration_duration": narration_duration,
            "shot_duration": target_duration,
            "speech_duration": narration_duration,
            "tolerance": tolerance,
            "shots": alignment_shots,
        },
        "repair_plan": repairs,
        "editorial_qc": {
            "status": "pass" if editorial_pass else "fail",
            "shots": editorial_shots,
            "plan_shots": len(shot_manifest),
            "narration_segments": len(narration_segments),
        },
        "visual_qc": {
            "status": "pass" if visual_pass else "fail",
            "threshold": threshold,
            "shots": visual_shots,
        },
        "release_evidence": {
            "selected_current": passed,
            "delivery": delivery,
        },
    }


def register(ctx: Any) -> None:
    ctx.register_tool(
        name="story_video_control",
        toolset="story_video",
        schema={"name": "story_video_control", "parameters": {"type": "object"}},
        handler=story_video_control,
    )


def _handle_story_video_control(args: dict[str, Any], **kwargs: Any) -> str:
    return json.dumps(story_video_control(args, **kwargs))


registry.register(
    "story_video_control",
    "story_video",
    {"name": "story_video_control", "parameters": {"type": "object"}},
    _handle_story_video_control,
    requires_env=[],
)

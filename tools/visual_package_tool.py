"""Registered provider-independent image-first visual package surface."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from agent.visual import build_visual_delivery
from tools.registry import registry


VISUAL_PACKAGE_SCHEMA = {"name": "visual_package_generate", "description": "Rank image candidates then animate only the selected current image.", "parameters": {"type": "object", "properties": {"image_tool": {"type": "string"}, "video_tool": {"type": "string"}, "run_stamp": {"type": "string"}}}}


def build_visual_package(candidates: Sequence[Mapping[str, Any]], *, provider_health: Mapping[str, Any], aesthetic_review: Mapping[str, Any], include_video: bool = True) -> dict[str, Any]:
    """Keep operational provider health separate from artifact judgment."""
    return {**build_visual_delivery(candidates, include_video=include_video), "provider_health": dict(provider_health), "aesthetic_review": dict(aesthetic_review)}


def _payload(raw: str | dict[str, Any]) -> dict[str, Any]:
    return json.loads(raw) if isinstance(raw, str) else dict(raw)


def _handle_visual_package_generate(args: dict[str, Any], **_kw: Any) -> str:
    """Dispatch only through named registered tools; providers remain plugins."""
    image_tool, video_tool = args.get("image_tool"), args.get("video_tool")
    if not isinstance(image_tool, str) or not isinstance(video_tool, str):
        return json.dumps({"status": "unavailable", "reason": "registered image and video tools required"})
    try:
        candidate_count = max(1, min(int(args.get("candidate_count", 3)), 8))
    except (TypeError, ValueError):
        candidate_count = 3
    stamp = str(args.get("run_stamp") or "")
    candidates = [_payload(registry.dispatch(image_tool, {"prompt": args.get("prompt", ""), "run_stamp": stamp})) for _ in range(candidate_count)]
    current = [candidate for candidate in candidates if not stamp or candidate.get("run_stamp") in (None, stamp)]
    healthy = [candidate for candidate in current if candidate.get("provider_health", {}).get("available", True) is not False]
    rejected = [candidate for candidate in candidates if candidate not in healthy]
    delivery = build_visual_package(healthy, provider_health=dict(healthy[0].get("provider_health", {"available": True, "tool": image_tool})) if healthy else {"available": False, "tool": image_tool}, aesthetic_review={"score": max((candidate.get("score", 0) for candidate in healthy), default=0)}, include_video=False)
    if delivery["status"] != "selected":
        return json.dumps({**delivery, "rejected_candidates": rejected})
    selected = delivery["selected"]
    video = _payload(registry.dispatch(video_tool, {"image": selected["artifact"], "width": selected.get("width"), "height": selected.get("height")}))
    geometry = {key: selected[key] for key in ("width", "height") if key in selected}
    delivery["delivery_manifest"] = [
        {"artifact": selected["artifact"], "selected_current": True, "kind": "image", "geometry": geometry, "run_stamp": stamp},
        {"artifact": video["video"], "source_artifact": selected["artifact"], "selected_current": True, "kind": "video", "geometry": geometry, "run_stamp": stamp},
    ]
    delivery["rejected_candidates"] = rejected
    if args.get("promotion_store"):
        from agent.visual.promotion_store import PromotionStore
        from pathlib import Path

        delivery["promotion"] = PromotionStore(Path(str(args["promotion_store"]))).promote(dict(args.get("promotion") or {}))
    return json.dumps(delivery)


registry.register("visual_package_generate", "image_gen", VISUAL_PACKAGE_SCHEMA, _handle_visual_package_generate, requires_env=[])

"""Natural-language handoff to the registered visual package contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from tools.visual_package_tool import build_visual_package
from tools.registry import registry


VISUAL_AGENT_SCHEMA = {"name": "visual_agent_generate", "description": "Natural language visual handoff.", "parameters": {"type": "object", "properties": {"prompt": {"type": "string"}, "image_tool": {"type": "string"}, "video_tool": {"type": "string"}}}}


def visual_agent_handoff(request: str, candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"natural_request": request, **build_visual_package(candidates, provider_health={"available": True}, aesthetic_review={"status": "unreviewed"})}


def _handle_visual_agent_generate(args: dict[str, Any], **_kw: Any) -> str:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt or not any(token in prompt.lower() for token in ("image", "video", "photo", "animate", "圖", "影片")):
        return json.dumps({"status": "unavailable", "reason": "natural visual request required"})
    package = registry.dispatch("visual_package_generate", dict(args))
    payload = json.loads(package) if isinstance(package, str) else dict(package)
    return json.dumps({"natural_request": prompt, **payload})


registry.register("visual_agent_generate", "image_gen", VISUAL_AGENT_SCHEMA, _handle_visual_agent_generate, requires_env=[])

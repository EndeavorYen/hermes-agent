"""Natural-language handoff to the registered visual package contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tools.visual_package_tool import build_visual_package


def visual_agent_handoff(request: str, candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"natural_request": request, **build_visual_package(candidates, provider_health={"available": True}, aesthetic_review={"status": "unreviewed"})}

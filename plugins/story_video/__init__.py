"""Story-video integration through an injected registered visual tool only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any


def request_selected_keyframes(shots: Sequence[Mapping[str, Any]], visual_tool: Callable[[dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
    """Request exactly one keyframe per already-selected shot."""
    return [visual_tool({"shot_id": shot["shot_id"], "selected_source": shot["selected_source"]}) for shot in shots]

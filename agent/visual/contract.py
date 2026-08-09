"""Small public contract for ranked image-first visual work."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def build_visual_delivery(candidates: Sequence[Mapping[str, Any]], *, include_video: bool = False) -> dict[str, Any]:
    """Select one current source and preserve its measured geometry for video."""
    ranked = sorted((dict(candidate) for candidate in candidates), key=lambda item: float(item.get("score", 0)), reverse=True)
    if not ranked:
        return {"status": "unavailable", "delivery_manifest": []}
    selected = ranked[0]
    source = selected.get("artifact")
    geometry = {key: selected[key] for key in ("width", "height") if key in selected}
    manifest = [{"artifact": source, "selected_current": True, "kind": "image", "geometry": geometry}]
    if include_video:
        manifest.append({"source_artifact": source, "selected_current": True, "kind": "video", "geometry": geometry})
    return {"status": "selected", "selected": selected, "ranked": ranked, "delivery_manifest": manifest}

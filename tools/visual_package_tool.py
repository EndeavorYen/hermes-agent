"""Registered provider-independent image-first visual package surface."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agent.visual import build_visual_delivery


def build_visual_package(candidates: Sequence[Mapping[str, Any]], *, provider_health: Mapping[str, Any], aesthetic_review: Mapping[str, Any], include_video: bool = True) -> dict[str, Any]:
    """Keep operational provider health separate from artifact judgment."""
    return {**build_visual_delivery(candidates, include_video=include_video), "provider_health": dict(provider_health), "aesthetic_review": dict(aesthetic_review)}

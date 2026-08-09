"""Public, engine-agnostic turn-control contract.

External controllers may provide an opaque envelope through the lifecycle hooks.
This module intentionally neither imports nor interprets any controller runtime.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


_ACTIONS = frozenset({"approve", "redirect", "stop", "unavailable"})
_FIELDS = ("action", "goal", "evidence", "route", "review", "bounded_correction")


def resolve_turn_origin(*, explicit_origin: str | None = None, write_origin: str | None = None) -> str:
    source = str(explicit_origin or write_origin or "").strip().lower()
    if source.startswith(("cron", "scheduled")):
        return "scheduled"
    if source.startswith(("replay", "resume")):
        return "resume"
    if source.startswith(("background", "subagent", "child_agent")):
        return "background"
    return "foreground"


def resolve_external_action(envelope: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Project an opaque controller envelope onto the stable generic surface."""
    if not isinstance(envelope, Mapping) or envelope.get("action") not in _ACTIONS:
        return None
    return {field: envelope[field] for field in _FIELDS if field in envelope}


__all__ = ["resolve_external_action", "resolve_turn_origin"]

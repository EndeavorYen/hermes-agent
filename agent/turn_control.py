"""Public, engine-agnostic turn-control contract.

External controllers may provide an opaque envelope through the lifecycle hooks.
This module intentionally neither imports nor interprets any controller runtime.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import Any, cast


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


def apply_external_action(envelope: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the host-neutral completion effect for an accepted action.

    The controller remains opaque: this only bounds repeat correction and
    translates the four public actions into finalizer-safe status metadata.
    """
    action = resolve_external_action(envelope)
    if action is None:
        return None
    requested_action = str(action["action"])
    correction = action.get("bounded_correction")
    remaining = correction.get("remaining") if isinstance(correction, Mapping) else None
    if requested_action == "redirect":
        # A redirect is a bounded request for another correction turn.  Do
        # not mutate the opaque Task 7 envelope; report the consumed value in
        # public finalizer metadata so callers can persist or route it.
        if not isinstance(remaining, int) or isinstance(remaining, bool) or remaining <= 0:
            return {
                "status": "budget_exhausted",
                "completed": False,
                "action": requested_action,
                "correction_remaining": 0,
                "correction_consumed": False,
            }
        return {
            "status": requested_action,
            "completed": False,
            "action": requested_action,
            "correction_remaining": remaining - 1,
            "correction_consumed": True,
        }
    if requested_action == "unavailable":
        return {"status": requested_action, "completed": False, "action": requested_action}
    return {"status": requested_action, "completed": True, "action": requested_action}


def schedule_external_correction(envelope: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Consume one redirect budget unit and return the next lifecycle input.

    A mutable Task 7 envelope is the durable hand-off state for the current
    conversation.  Updating it here makes repeated redirects bounded across
    real continuation cycles rather than merely annotating the final result.
    """
    effect = apply_external_action(envelope)
    if effect is None or effect["status"] != "redirect":
        return effect
    remaining = int(effect["correction_remaining"])
    if isinstance(envelope, MutableMapping):
        mutable_envelope = cast(MutableMapping[str, Any], envelope)
        correction = mutable_envelope.get("bounded_correction")
        if isinstance(correction, MutableMapping):
            correction["remaining"] = remaining
        else:
            mutable_envelope["bounded_correction"] = {"remaining": remaining}
    action = resolve_external_action(envelope)
    review = action.get("review") if action else None
    goal = action.get("goal") if action else None
    if isinstance(review, str) and review.strip():
        correction_input = review.strip()
    elif isinstance(goal, str) and goal.strip():
        correction_input = goal.strip()
    else:
        correction_input = "Apply the external review and continue with a corrected response."
    return {**effect, "correction_input": correction_input}


__all__ = ["apply_external_action", "resolve_external_action", "resolve_turn_origin", "schedule_external_correction"]

from __future__ import annotations

from agent.raphael.runtime_api import (
    build_plugin_observation,
    disable_plugin_mode,
    enable_plugin_mode,
    plugin_doctor,
    plugin_effective_enabled,
    render_plugin_skill_summary,
    render_plugin_status,
    scan_plugin_shadow_opportunities,
)

_DISABLED_MESSAGE = (
    "Raphael mode is disabled. Use /raphael-enable or `hermes raphael enable` "
    "to re-enable /raphael-status."
)
_SKILL_TRACE_DISABLED_MESSAGE = (
    "Raphael Skill Trace is disabled. Use /raphael-enable or "
    "`hermes raphael enable` first, then set raphael.skill_trace.enabled: true "
    "to enable /raphael-skills."
)


def _raphael_enabled() -> bool:
    return plugin_effective_enabled()


def handle_status(raw_args: str) -> str:
    if raw_args.strip():
        return "Usage: /raphael-status"
    if not _raphael_enabled():
        return _DISABLED_MESSAGE
    return render_plugin_status()


def handle_skills(raw_args: str) -> str:
    if raw_args.strip():
        return "Usage: /raphael-skills"
    summary = render_plugin_skill_summary()
    if summary is None:
        return _SKILL_TRACE_DISABLED_MESSAGE
    return summary


def handle_doctor(raw_args: str) -> str:
    if raw_args.strip():
        return "Usage: /raphael-doctor"
    return plugin_doctor()


def handle_enable(raw_args: str) -> str:
    if raw_args.strip():
        return "Usage: /raphael-enable"
    return enable_plugin_mode()


def handle_disable(raw_args: str) -> str:
    if raw_args.strip():
        return "Usage: /raphael-disable"
    return disable_plugin_mode()


def handle_pre_llm_call(
    *,
    user_message="",
    conversation_history=None,
    turn_origin="foreground",
    runtime_contract=None,
    **_kwargs,
):
    context = build_plugin_observation(
        user_message=user_message,
        conversation_history=conversation_history,
        turn_origin=turn_origin,
        runtime_contract=runtime_contract,
    )
    if not context:
        return None
    try:
        scan_plugin_shadow_opportunities()
    except Exception:
        # Shadow intelligence must never block the foreground request.
        pass
    return {"context": context}


def register(ctx) -> None:
    ctx.register_hook("pre_llm_call", handle_pre_llm_call)
    ctx.register_command(
        "raphael-status",
        handle_status,
        description="Show Raphael Sage King status",
        args_hint="",
    )
    ctx.register_command(
        "raphael-skills",
        handle_skills,
        description="Show Raphael skill evolution traces",
        args_hint="",
    )
    ctx.register_command(
        "raphael-doctor",
        handle_doctor,
        description="Check Raphael local setup",
        args_hint="",
    )
    ctx.register_command(
        "raphael-enable",
        handle_enable,
        description="Enable Raphael mode",
        args_hint="",
    )
    ctx.register_command(
        "raphael-disable",
        handle_disable,
        description="Disable Raphael mode",
        args_hint="",
    )

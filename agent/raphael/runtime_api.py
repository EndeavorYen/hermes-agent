"""Versioned public facade between Hermes and the bundled Raphael plugin."""

from __future__ import annotations

from dataclasses import dataclass
import re

from agent.raphael.config import raphael_effective_enabled as _effective_enabled
from agent.raphael.evolution import read_evolution_records as _read_evolution_records
from agent.raphael.observer import build_raphael_observation_context as _build_observation
from agent.raphael.opportunity import (
    opportunity_health as _opportunity_health,
    read_opportunity_records as _read_opportunity_records,
    scan_shadow_opportunities as _scan_shadow_opportunities,
)
from agent.raphael.skill_trace import (
    render_skill_summary as _render_skill_summary,
    summarize_skill_usage as _summarize_skill_usage,
)
from agent.raphael.state import read_state as _read_state
from agent.raphael.status import (
    collect_curator_health as _collect_curator_health,
    render_status as _render_status,
)
from hermes_cli.config import load_config as _load_config
from hermes_cli.config import read_raw_config as _read_raw_config
from hermes_cli.raphael_cmd import (
    disable_raphael_mode as _disable_mode,
    enable_raphael_mode as _enable_mode,
    raphael_setup_doctor as _setup_doctor,
)

RAPHAEL_RUNTIME_API_VERSION = 1
RAPHAEL_STATE_SCHEMA_VERSION = 2
RAPHAEL_VERSION = "1.0.0"


class RaphaelCompatibilityError(ValueError):
    """Raised when a Raphael release cannot run on the active Hermes runtime."""


@dataclass(frozen=True)
class RaphaelVersionContract:
    raphael_version: str
    runtime_api: int
    requires_hermes: str
    state_schema: int

    def assert_compatible(
        self,
        *,
        hermes_version: str,
        runtime_api: int,
        state_schema: int,
    ) -> None:
        if runtime_api != self.runtime_api:
            raise RaphaelCompatibilityError(
                f"incompatible runtime API {runtime_api}; expected {self.runtime_api}"
            )
        if state_schema != self.state_schema:
            raise RaphaelCompatibilityError(
                f"incompatible state schema {state_schema}; expected {self.state_schema}"
            )
        if not _matches_version_range(hermes_version, self.requires_hermes):
            raise RaphaelCompatibilityError(
                f"incompatible Hermes version {hermes_version}; "
                f"requires {self.requires_hermes}"
            )


def _version_tuple(value: str) -> tuple[int, int, int, int]:
    parts = [int(part) for part in re.findall(r"\d+", str(value))[:4]]
    if not parts:
        raise RaphaelCompatibilityError(f"invalid Hermes version {value!r}")
    return tuple((parts + [0] * 4)[:4])


def _matches_version_range(version_text: str, requirement: str) -> bool:
    version = _version_tuple(version_text)
    clauses = [clause.strip() for clause in str(requirement).split(",") if clause.strip()]
    if not clauses:
        raise RaphaelCompatibilityError("requires_hermes must contain a version range")
    for clause in clauses:
        match = re.fullmatch(r"(>=|<=|==|>|<)\s*([0-9]+(?:\.[0-9]+){0,3})", clause)
        if match is None:
            raise RaphaelCompatibilityError(
                f"unsupported Hermes version requirement {clause!r}"
            )
        operator, target_text = match.groups()
        target = _version_tuple(target_text)
        comparisons = {
            ">=": version >= target,
            "<=": version <= target,
            "==": version == target,
            ">": version > target,
            "<": version < target,
        }
        if not comparisons[operator]:
            return False
    return True


def current_version_contract() -> RaphaelVersionContract:
    return RaphaelVersionContract(
        raphael_version=RAPHAEL_VERSION,
        runtime_api=RAPHAEL_RUNTIME_API_VERSION,
        requires_hermes=">=2026.7.7.2,<2026.8",
        state_schema=RAPHAEL_STATE_SCHEMA_VERSION,
    )


def plugin_effective_enabled() -> bool:
    return _effective_enabled(_plugin_config(), require_default_conversation=False)


def render_plugin_status() -> str:
    config = _plugin_config()
    state = _read_state()
    mission = state.active_mission
    return _render_status(
        state,
        max_cards=_bounded_config_int(config, ("raphael", "max_status_cards"), 20, 1),
        evolution_records=_read_evolution_records(limit=5),
        mission_state=mission.to_dict() if mission is not None else None,
        curator_health=_collect_curator_health(),
        opportunity_health=_opportunity_health(_read_opportunity_records()),
    )


def render_plugin_skill_summary() -> str | None:
    config = _plugin_config()
    if not plugin_effective_enabled():
        return None
    skill_trace = _nested(config, "raphael", "skill_trace", default={})
    if isinstance(skill_trace, dict) and skill_trace.get("enabled", True) is not True:
        return None
    summaries = _summarize_skill_usage(
        max_rows=_bounded_config_int(config, ("raphael", "skill_trace", "max_summary_rows"), 20, 0),
        max_trace_events=_bounded_config_int(config, ("raphael", "skill_trace", "max_trace_events"), 500, 0),
    )
    return _render_skill_summary(summaries)


def plugin_doctor() -> str:
    return _setup_doctor().message


def enable_plugin_mode() -> str:
    return _enable_mode().message


def disable_plugin_mode() -> str:
    return _disable_mode().message


def build_plugin_observation(
    *,
    user_message="",
    conversation_history=None,
    turn_origin="foreground",
    runtime_contract=None,
) -> str:
    return _build_observation(
        user_message,
        conversation_history=conversation_history,
        turn_origin=turn_origin,
        runtime_contract=runtime_contract,
        include_control_context=False,
    )


def scan_plugin_shadow_opportunities() -> None:
    state = _read_state()
    mission = state.active_mission
    _scan_shadow_opportunities(
        active_mission=mission.to_dict() if mission is not None else None,
        evolution_records=_read_evolution_records(limit=100),
        config=_plugin_config(),
    )


def _plugin_config() -> dict:
    try:
        config = _read_raw_config()
    except Exception:
        config = _load_config()
    return config if isinstance(config, dict) else {}


def _nested(config: dict, *path: str, default=None):
    current = config
    for key in path:
        if not isinstance(current, dict):
            return default
        current = current.get(key, default)
    return current


def _bounded_config_int(
    config: dict, path: tuple[str, ...], default: int, minimum: int
) -> int:
    raw = _nested(config, *path, default=default)
    if isinstance(raw, bool):
        return default
    try:
        return max(minimum, int(raw))
    except (TypeError, ValueError):
        return default


__all__ = [
    "RAPHAEL_RUNTIME_API_VERSION",
    "RAPHAEL_STATE_SCHEMA_VERSION",
    "RAPHAEL_VERSION",
    "RaphaelCompatibilityError",
    "RaphaelVersionContract",
    "build_plugin_observation",
    "current_version_contract",
    "disable_plugin_mode",
    "enable_plugin_mode",
    "plugin_doctor",
    "plugin_effective_enabled",
    "render_plugin_skill_summary",
    "render_plugin_status",
    "scan_plugin_shadow_opportunities",
]

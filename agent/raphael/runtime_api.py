"""Versioned public facade between Hermes and the bundled Raphael plugin."""

from __future__ import annotations

from dataclasses import dataclass
import re

from agent.raphael.config import raphael_effective_enabled
from agent.raphael.evolution import read_evolution_records
from agent.raphael.observer import build_raphael_observation_context
from agent.raphael.opportunity import (
    opportunity_health,
    read_opportunity_records,
    scan_shadow_opportunities,
)
from agent.raphael.skill_trace import render_skill_summary, summarize_skill_usage
from agent.raphael.state import read_state
from agent.raphael.status import collect_curator_health, render_status
from hermes_cli.config import cfg_get, load_config, read_raw_config
from hermes_cli.raphael_cmd import (
    disable_raphael_mode,
    enable_raphael_mode,
    raphael_setup_doctor,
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


__all__ = [
    "RAPHAEL_RUNTIME_API_VERSION",
    "RAPHAEL_STATE_SCHEMA_VERSION",
    "RAPHAEL_VERSION",
    "RaphaelCompatibilityError",
    "RaphaelVersionContract",
    "build_raphael_observation_context",
    "cfg_get",
    "collect_curator_health",
    "current_version_contract",
    "disable_raphael_mode",
    "enable_raphael_mode",
    "load_config",
    "opportunity_health",
    "raphael_effective_enabled",
    "raphael_setup_doctor",
    "read_evolution_records",
    "read_opportunity_records",
    "read_raw_config",
    "read_state",
    "render_skill_summary",
    "render_status",
    "scan_shadow_opportunities",
    "summarize_skill_usage",
]

"""Versioned public facade between Hermes and the bundled Raphael plugin."""

from __future__ import annotations

from dataclasses import dataclass
import re

from agent.raphael.config import raphael_effective_enabled
from agent.raphael.evolution import read_evolution_records
from agent.raphael.observer import build_raphael_observation_context
from agent.raphael.opportunity import opportunity_health, read_opportunity_records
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
        version = _version_tuple(hermes_version)
        if not (_version_tuple("2026.7.7.2") <= version < _version_tuple("2026.8")):
            raise RaphaelCompatibilityError(
                f"incompatible Hermes version {hermes_version}; "
                f"requires {self.requires_hermes}"
            )


def _version_tuple(value: str) -> tuple[int, int, int, int]:
    parts = [int(part) for part in re.findall(r"\d+", str(value))[:4]]
    if not parts:
        raise RaphaelCompatibilityError(f"invalid Hermes version {value!r}")
    return tuple((parts + [0] * 4)[:4])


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
    "summarize_skill_usage",
]

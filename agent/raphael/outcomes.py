"""Privacy-safe strategy and outcome contracts for Raphael decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
import math
import re
from typing import Any

from agent.raphael.redaction import redact_trace_payload
from agent.raphael.state import get_raphael_state_dir, raphael_state_lock

_CONFIDENCE_SOURCES = frozenset({"heuristic", "planner", "calibrated"})
_RISKS = frozenset({"R0", "R1", "R2", "R3"})
_COSTS = frozenset({"low", "medium", "high"})
_PRIVATE_PATH_RE = re.compile(r"(?:/Users|/private/tmp|/private/var|/var/folders|/tmp)/[^\s]+")
_SECRET_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{3,}|xox[baprs]-[A-Za-z0-9_-]{3,}|gh[pousr]_[A-Za-z0-9_-]{3,})\b"
)


@dataclass(frozen=True)
class StrategyCandidate:
    strategy: str
    expected_value: float
    confidence: float
    confidence_source: str
    cost: str
    risk: str
    reversible: bool
    calibration_samples: int = 0

    def __post_init__(self) -> None:
        if not str(self.strategy).strip():
            raise ValueError("strategy must be a non-empty string")
        _bounded_number(self.expected_value, "expected_value", maximum=1.0)
        _bounded_number(self.confidence, "confidence", maximum=1.0)
        if self.confidence_source not in _CONFIDENCE_SOURCES:
            raise ValueError("confidence_source must be heuristic, planner, or calibrated")
        if self.cost not in _COSTS:
            raise ValueError("cost must be low, medium, or high")
        if self.risk not in _RISKS:
            raise ValueError("risk must be R0, R1, R2, or R3")
        if not isinstance(self.reversible, bool):
            raise ValueError("reversible must be boolean")
        if (
            isinstance(self.calibration_samples, bool)
            or not isinstance(self.calibration_samples, int)
            or self.calibration_samples < 0
        ):
            raise ValueError("calibration_samples must be a non-negative integer")
        if self.confidence_source == "calibrated" and self.calibration_samples < 20:
            raise ValueError("calibration_samples must be at least 20 for calibrated confidence")

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "StrategyCandidate":
        return cls(
            strategy=payload.get("strategy"),
            expected_value=payload.get("expected_value"),
            confidence=payload.get("confidence"),
            confidence_source=payload.get("confidence_source"),
            cost=payload.get("cost"),
            risk=payload.get("risk"),
            reversible=payload.get("reversible"),
            calibration_samples=payload.get("calibration_samples", 0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "expected_value": self.expected_value,
            "confidence": self.confidence,
            "confidence_source": self.confidence_source,
            "cost": self.cost,
            "risk": self.risk,
            "reversible": self.reversible,
            "calibration_samples": self.calibration_samples,
        }


@dataclass(frozen=True)
class DecisionOutcome:
    outcome_id: str
    turn_id: str
    mission_id: str
    completed: bool
    corrected: bool
    reopened: bool
    proof_valid: bool
    latency_ms: float
    cost_units: float
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.outcome_id).strip():
            raise ValueError("outcome_id must be a non-empty string")
        if not str(self.turn_id).strip():
            raise ValueError("turn_id must be a non-empty string")
        for name in ("completed", "corrected", "reopened", "proof_valid"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be boolean")
        _bounded_number(self.latency_ms, "latency_ms")
        _bounded_number(self.cost_units, "cost_units")
        if not isinstance(self.metadata, Mapping):
            raise ValueError("metadata must be a mapping")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "raphael.decision_outcome.v1",
            "outcome_id": _sanitize_text(self.outcome_id),
            "turn_id": _sanitize_text(self.turn_id),
            "mission_id": _sanitize_text(self.mission_id),
            "completed": self.completed,
            "corrected": self.corrected,
            "reopened": self.reopened,
            "proof_valid": self.proof_valid,
            "latency_ms": float(self.latency_ms),
            "cost_units": float(self.cost_units),
            "metadata": _sanitize_metadata(redact_trace_payload(dict(self.metadata))),
        }


def get_outcomes_path():
    return get_raphael_state_dir() / "outcomes.jsonl"


def append_outcome(outcome: DecisionOutcome) -> None:
    with raphael_state_lock():
        path = get_outcomes_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(outcome.to_dict(), sort_keys=True) + "\n")


def read_outcomes(*, limit: int = 500) -> list[dict[str, Any]]:
    path = get_outcomes_path()
    if not path.is_file() or limit <= 0:
        return []
    records: list[dict[str, Any]] = []
    with raphael_state_lock():
        for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                payload = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and _valid_outcome_record(payload):
                records.append(payload)
    return records


def summarize_outcomes(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    valid = [record for record in records if isinstance(record, Mapping)]
    count = len(valid)
    if not count:
        return {
            "sample_count": 0,
            "completion_rate": 0.0,
            "correction_rate": 0.0,
            "reopen_rate": 0.0,
            "proof_valid_rate": 0.0,
            "average_latency_ms": 0.0,
            "total_cost_units": 0.0,
        }
    return {
        "sample_count": count,
        "completion_rate": _rate(valid, "completed"),
        "correction_rate": _rate(valid, "corrected"),
        "reopen_rate": _rate(valid, "reopened"),
        "proof_valid_rate": _rate(valid, "proof_valid"),
        "average_latency_ms": round(
            sum(_safe_metric(item.get("latency_ms")) for item in valid) / count, 3
        ),
        "total_cost_units": round(
            sum(_safe_metric(item.get("cost_units")) for item in valid), 3
        ),
    }


def _rate(records: Sequence[Mapping[str, Any]], key: str) -> float:
    return round(sum(item.get(key) is True for item in records) / len(records), 4)


def _safe_metric(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else 0.0


def _bounded_number(value: Any, name: str, *, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{name} must be a non-negative finite number")
    if maximum is not None and number > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return number


def _sanitize_metadata(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _sanitize_metadata(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_metadata(item) for item in value]
    if isinstance(value, str):
        return _SECRET_RE.sub("[redacted]", _PRIVATE_PATH_RE.sub("[private-path]", value))
    return value


def _sanitize_text(value: Any) -> str:
    return _SECRET_RE.sub(
        "[redacted]", _PRIVATE_PATH_RE.sub("[private-path]", str(value))
    )[:240]


def _valid_outcome_record(payload: Mapping[str, Any]) -> bool:
    if payload.get("schema_version") != "raphael.decision_outcome.v1":
        return False
    if not all(isinstance(payload.get(key), str) for key in ("outcome_id", "turn_id", "mission_id")):
        return False
    if not payload.get("outcome_id") or not payload.get("turn_id"):
        return False
    if not all(isinstance(payload.get(key), bool) for key in ("completed", "corrected", "reopened", "proof_valid")):
        return False
    for key in ("latency_ms", "cost_units"):
        value = payload.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if not math.isfinite(float(value)) or float(value) < 0:
            return False
    return isinstance(payload.get("metadata"), Mapping)


__all__ = [
    "DecisionOutcome",
    "StrategyCandidate",
    "append_outcome",
    "get_outcomes_path",
    "read_outcomes",
    "summarize_outcomes",
]

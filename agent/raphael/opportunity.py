"""Governed, shadow-only opportunity detection for Raphael."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any

from agent.raphael.state import get_raphael_state_dir, raphael_state_lock
from utils import atomic_json_write

_GOAL_STATUSES = frozenset({"active", "paused", "blocked", "completed"})
_PRIVATE_PATH_RE = re.compile(r"(?:/Users|/private/tmp|/private/var|/var/folders|/tmp)/[^\s]+")
_SECRET_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{3,}|xox[baprs]-[A-Za-z0-9_-]{3,}|gh[pousr]_[A-Za-z0-9_-]{3,})\b"
)


@dataclass(frozen=True)
class GoalNode:
    goal_id: str
    summary: str
    status: str
    dependencies: tuple[str, ...]
    blocker_ids: tuple[str, ...]
    deadline: datetime | None

    def __post_init__(self) -> None:
        if not self.goal_id.strip():
            raise ValueError("goal_id must not be empty")
        if self.status not in _GOAL_STATUSES:
            raise ValueError("status must be active, paused, blocked, or completed")
        object.__setattr__(self, "dependencies", tuple(self.dependencies))
        object.__setattr__(self, "blocker_ids", tuple(self.blocker_ids))
        if self.deadline is not None:
            object.__setattr__(self, "deadline", _ensure_utc(self.deadline))

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal_id": _safe_key(self.goal_id),
            "summary": _sanitize_text(self.summary),
            "status": self.status,
            "dependencies": [_safe_key(item) for item in self.dependencies],
            "blocker_ids": [_safe_key(item) for item in self.blocker_ids],
            "deadline": self.deadline.isoformat() if self.deadline else None,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "GoalNode":
        deadline = _parse_datetime(payload.get("deadline"))
        return cls(
            goal_id=str(payload.get("goal_id") or ""),
            summary=str(payload.get("summary") or ""),
            status=str(payload.get("status") or ""),
            dependencies=tuple(payload.get("dependencies") or ()),
            blocker_ids=tuple(payload.get("blocker_ids") or ()),
            deadline=deadline,
        )


@dataclass(frozen=True)
class OpportunityPolicy:
    mode: str = "shadow"
    stale_after_seconds: int = 86400
    cooldown_seconds: int = 3600
    expiry_seconds: int = 86400

    def __post_init__(self) -> None:
        if self.mode not in {"shadow", "active"}:
            raise ValueError("mode must be shadow or active")
        for name in ("stale_after_seconds", "cooldown_seconds", "expiry_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")


@dataclass(frozen=True)
class Opportunity:
    opportunity_id: str
    dedupe_key: str
    kind: str
    summary: str
    recommended_action: str
    expected_user_value: float
    confidence: float
    urgency: str
    interruption_cost: str
    risk: str
    estimated_cost: str
    observed_at: datetime
    expires_at: datetime
    shadow_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "raphael.opportunity.v1",
            "opportunity_id": _sanitize_text(self.opportunity_id),
            "dedupe_key": _sanitize_text(self.dedupe_key),
            "kind": _sanitize_text(self.kind),
            "summary": _sanitize_text(self.summary),
            "recommended_action": _sanitize_text(self.recommended_action),
            "expected_user_value": self.expected_user_value,
            "confidence": self.confidence,
            "urgency": _sanitize_text(self.urgency),
            "interruption_cost": _sanitize_text(self.interruption_cost),
            "risk": _sanitize_text(self.risk),
            "estimated_cost": _sanitize_text(self.estimated_cost),
            "observed_at": self.observed_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
            "shadow_only": self.shadow_only,
            "executed": False,
            "notified": False,
        }


def detect_opportunities(
    *,
    active_mission: Mapping[str, Any] | None,
    resolved_blockers: Sequence[str],
    recurring_failures: Mapping[str, int],
    runtime_anomalies: Sequence[str],
    prior_records: Sequence[Mapping[str, Any]],
    policy: OpportunityPolicy,
    now: datetime | None = None,
    sufficient_evidence: Sequence[str] = (),
    preparation_candidates: Sequence[str] = (),
) -> tuple[Opportunity, ...]:
    observed_at = _ensure_utc(now or datetime.now(timezone.utc))
    specs: list[tuple[str, str, str, str, float, float]] = []
    if isinstance(active_mission, Mapping) and active_mission.get("proof_status") != "complete":
        updated_at = _parse_datetime(active_mission.get("updated_at"))
        if updated_at and (observed_at - updated_at).total_seconds() >= policy.stale_after_seconds:
            mission_id = _safe_key(active_mission.get("mission_id") or "active")
            specs.append(("stale_mission", mission_id, "Active mission is stale", "check_mission_status", 0.72, 0.82))
    for blocker in resolved_blockers:
        key = _safe_key(blocker)
        specs.append(("resolved_blocker", key, f"Resolved blocker: {blocker}", "prepare_mission_resume", 0.8, 0.74))
    for failure_class, count in recurring_failures.items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 2:
            continue
        key = _safe_key(failure_class)
        specs.append(("recurring_failure", key, f"Recurring failure: {failure_class} ({count})", "prepare_failure_replay", 0.76, 0.8))
    for anomaly in runtime_anomalies:
        key = _safe_key(anomaly)
        specs.append(("runtime_anomaly", key, f"Runtime anomaly: {anomaly}", "check_runtime_status", 0.68, 0.86))
    for evidence in sufficient_evidence:
        key = _safe_key(evidence)
        specs.append(("sufficient_evidence", key, f"Sufficient evidence: {evidence}", "prepare_proof_review", 0.78, 0.8))
    for candidate in preparation_candidates:
        key = _safe_key(candidate)
        specs.append(("low_risk_preparation", key, f"Preparation candidate: {candidate}", "prepare_next_action", 0.7, 0.72))

    recent = _recent_dedupe_keys(prior_records, observed_at, policy.cooldown_seconds)
    opportunities = []
    for kind, key, summary, action, value, confidence in specs:
        dedupe_key = f"{kind}:{key}"
        if dedupe_key in recent:
            continue
        digest = hashlib.sha256(f"{dedupe_key}|{observed_at.isoformat()}".encode()).hexdigest()[:16]
        risk = "R2" if kind in {"recurring_failure", "low_risk_preparation"} else "R1"
        opportunities.append(
            Opportunity(
                opportunity_id=f"opportunity-{digest}",
                dedupe_key=dedupe_key,
                kind=kind,
                summary=summary,
                recommended_action=action,
                expected_user_value=value,
                confidence=confidence,
                urgency="medium",
                interruption_cost="low",
                risk=risk,
                estimated_cost="low",
                observed_at=observed_at,
                expires_at=observed_at + timedelta(seconds=policy.expiry_seconds),
                shadow_only=True,
            )
        )
    return tuple(opportunities)


def record_shadow_opportunities(
    opportunities: Sequence[Opportunity], *, policy: OpportunityPolicy
) -> None:
    if policy.mode != "shadow":
        raise ValueError("opportunity recorder is shadow-only")
    if not opportunities:
        return
    with raphael_state_lock():
        path = get_opportunities_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            for opportunity in opportunities:
                if not opportunity.shadow_only:
                    raise ValueError("opportunity must be shadow-only")
                stream.write(json.dumps(opportunity.to_dict(), sort_keys=True) + "\n")


def get_opportunities_path():
    return get_raphael_state_dir() / "opportunities.jsonl"


def get_goal_graph_path():
    return get_raphael_state_dir() / "goal_graph.json"


def write_goal_graph(nodes: Sequence[GoalNode]) -> None:
    payload = {
        "schema_version": "raphael.goal_graph.v1",
        "nodes": [node.to_dict() for node in nodes],
    }
    with raphael_state_lock():
        atomic_json_write(get_goal_graph_path(), payload, sort_keys=True)


def read_goal_graph() -> tuple[GoalNode, ...]:
    path = get_goal_graph_path()
    if not path.is_file():
        return ()
    with raphael_state_lock():
        payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping) or payload.get("schema_version") != "raphael.goal_graph.v1":
        raise ValueError("unsupported Raphael goal graph schema")
    raw_nodes = payload.get("nodes")
    if not isinstance(raw_nodes, list):
        raise ValueError("goal graph nodes must be a list")
    return tuple(GoalNode.from_mapping(item) for item in raw_nodes if isinstance(item, Mapping))


def read_opportunity_records(*, limit: int = 500) -> list[dict[str, Any]]:
    path = get_opportunities_path()
    if not path.is_file() or limit <= 0:
        return []
    records = []
    with raphael_state_lock():
        for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                records.append(item)
    return records


def opportunity_health(
    records: Sequence[Mapping[str, Any]], *, now: datetime | None = None
) -> dict[str, Any]:
    current = _ensure_utc(now or datetime.now(timezone.utc))
    active = [
        item
        for item in records
        if isinstance(item, Mapping)
        and (expires := _parse_datetime(item.get("expires_at"))) is not None
        and expires > current
    ]
    return {
        "mode": "shadow",
        "recorded": len(active),
        "executed": sum(item.get("executed") is True for item in active),
        "notified": sum(item.get("notified") is True for item in active),
    }


def scan_shadow_opportunities(
    *,
    active_mission: Mapping[str, Any] | None,
    evolution_records: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> tuple[Opportunity, ...]:
    raphael = config.get("raphael") if isinstance(config, Mapping) else {}
    raphael = raphael if isinstance(raphael, Mapping) else {}
    raw_policy = raphael.get("opportunity")
    raw_policy = raw_policy if isinstance(raw_policy, Mapping) else {}
    policy = OpportunityPolicy(
        mode="shadow",
        stale_after_seconds=_non_negative_int(raw_policy.get("stale_after_seconds"), 86400),
        cooldown_seconds=_non_negative_int(raw_policy.get("cooldown_seconds"), 3600),
        expiry_seconds=_non_negative_int(raw_policy.get("expiry_seconds"), 86400),
    )
    failure_counts: dict[str, int] = {}
    resolved_blockers: list[str] = []
    runtime_anomalies: list[str] = []
    for record in evolution_records:
        if not isinstance(record, Mapping):
            continue
        metadata = record.get("metadata")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        key = str(metadata.get("failure_cluster_id") or "").strip()
        if key:
            failure_counts[key] = failure_counts.get(key, 0) + 1
        resolved_blockers.extend(_string_values(metadata.get("resolved_blockers")))
        resolved_blockers.extend(_string_values(metadata.get("resolved_blocker")))
        runtime_anomalies.extend(_string_values(metadata.get("runtime_anomalies")))
        runtime_anomalies.extend(_string_values(metadata.get("runtime_anomaly")))
    resolved_blockers.extend(_write_active_goal_graph(active_mission))
    evidence = (
        _string_values(active_mission.get("last_evidence"))
        if isinstance(active_mission, Mapping)
        and str(active_mission.get("proof_status") or "") not in {"passed", "complete"}
        else ()
    )
    preparation = ()
    if isinstance(active_mission, Mapping):
        next_action = str(active_mission.get("next_action") or "").strip()
        if next_action and str(active_mission.get("phase") or "") in {"paused", "blocked"}:
            preparation = (next_action,)
    prior = read_opportunity_records()
    opportunities = detect_opportunities(
        active_mission=active_mission,
        resolved_blockers=tuple(dict.fromkeys(resolved_blockers)),
        recurring_failures=failure_counts,
        runtime_anomalies=tuple(dict.fromkeys(runtime_anomalies)),
        prior_records=prior,
        policy=policy,
        now=now,
        sufficient_evidence=evidence,
        preparation_candidates=preparation,
    )
    record_shadow_opportunities(opportunities, policy=policy)
    return opportunities


def _write_active_goal_graph(
    active_mission: Mapping[str, Any] | None,
) -> tuple[str, ...]:
    previous = list(read_goal_graph())
    if not isinstance(active_mission, Mapping):
        paused = tuple(_paused_goal(node) for node in previous)
        write_goal_graph(paused)
        return ()
    phase = str(active_mission.get("phase") or "").strip().lower()
    proof_status = str(active_mission.get("proof_status") or "").strip().lower()
    blockers = _string_values(active_mission.get("blockers"))
    if proof_status in {"passed", "complete"}:
        status = "completed"
    elif phase == "paused":
        status = "paused"
    elif blockers or phase == "blocked":
        status = "blocked"
    else:
        status = "active"
    goal_id = _safe_key(active_mission.get("mission_id") or "active")
    blocker_ids = tuple(_safe_key(item) for item in blockers)
    prior_current = next(
        (node for node in previous if node.goal_id == goal_id), None
    )
    resolved = (
        tuple(item for item in prior_current.blocker_ids if item not in blocker_ids)
        if prior_current is not None
        else ()
    )
    current = GoalNode(
        goal_id=goal_id,
        summary=str(active_mission.get("goal") or "Active mission"),
        status=status,
        dependencies=tuple(
            _safe_key(item)
            for item in _string_values(active_mission.get("dependencies"))
        ),
        blocker_ids=blocker_ids,
        deadline=_parse_datetime(active_mission.get("deadline")),
    )
    retained = tuple(
        _paused_goal(node) for node in previous if node.goal_id != goal_id
    )[:49]
    write_goal_graph((current, *retained))
    return resolved


def _paused_goal(node: GoalNode) -> GoalNode:
    if node.status != "active":
        return node
    return GoalNode(
        goal_id=node.goal_id,
        summary=node.summary,
        status="paused",
        dependencies=node.dependencies,
        blocker_ids=node.blocker_ids,
        deadline=node.deadline,
    )


def _string_values(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        text = value.strip()
        return (text,) if text else ()
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    return ()


def _recent_dedupe_keys(records, now: datetime, cooldown_seconds: int) -> set[str]:
    keys = set()
    for record in records:
        if not isinstance(record, Mapping):
            continue
        observed = _parse_datetime(record.get("observed_at"))
        if observed and 0 <= (now - observed).total_seconds() < cooldown_seconds:
            keys.add(str(record.get("dedupe_key") or ""))
    return keys


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _ensure_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _safe_key(value: Any) -> str:
    sanitized = _sanitize_text(str(value or "").strip())
    text = re.sub(r"[^a-zA-Z0-9_.-]+", "_", sanitized).strip("_")
    return text[:96] or "unknown"


def _sanitize_text(value: str) -> str:
    return _SECRET_RE.sub(
        "[redacted]", _PRIVATE_PATH_RE.sub("[private-path]", str(value))
    )[:240]


def _non_negative_int(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return default
    return value


__all__ = [
    "GoalNode", "Opportunity", "OpportunityPolicy", "detect_opportunities",
    "get_goal_graph_path", "get_opportunities_path", "opportunity_health",
    "read_goal_graph", "read_opportunity_records", "record_shadow_opportunities",
    "scan_shadow_opportunities", "write_goal_graph",
]

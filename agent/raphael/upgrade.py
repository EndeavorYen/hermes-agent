"""Fail-closed transaction contracts for Raphael Edition upgrades."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import math
import re
from typing import Any, Protocol

from agent.raphael.runtime_api import (
    RaphaelCompatibilityError,
    RaphaelVersionContract,
    current_version_contract,
)

UPGRADE_PHASES = (
    "preflight",
    "resolve",
    "stage",
    "snapshot",
    "migrate",
    "activate",
    "verify",
    "commit",
)


class UpgradeManifestError(ValueError):
    """Raised when a release manifest is malformed or untrusted."""


class UpgradeHost(Protocol):
    def run_phase(
        self, phase: str, manifest: "UpgradeManifest"
    ) -> Mapping[str, Any]: ...

    def rollback(self, snapshot_id: str) -> Mapping[str, Any]: ...

    def check_phase(
        self, phase: str, manifest: "UpgradeManifest"
    ) -> Mapping[str, Any]: ...

    def abort(self) -> None: ...


@dataclass(frozen=True)
class UpgradeManifest:
    raphael_version: str
    runtime_api: int
    requires_hermes: str
    state_schema: int
    payload_sha256: str

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "UpgradeManifest":
        version = _required_text(payload, "raphael_version")
        requirement = _required_text(payload, "requires_hermes")
        runtime_api = _required_int(payload, "runtime_api")
        state_schema = _required_int(payload, "state_schema")
        digest = _required_text(payload, "payload_sha256").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise UpgradeManifestError("payload_sha256 must be 64 lowercase hex chars")
        return cls(
            raphael_version=version,
            runtime_api=runtime_api,
            requires_hermes=requirement,
            state_schema=state_schema,
            payload_sha256=digest,
        )

    def version_contract(self) -> RaphaelVersionContract:
        return RaphaelVersionContract(
            raphael_version=self.raphael_version,
            runtime_api=self.runtime_api,
            requires_hermes=self.requires_hermes,
            state_schema=self.state_schema,
        )


@dataclass(frozen=True)
class UpgradeReport:
    status: str
    raphael_version: str
    phases: tuple[Mapping[str, Any], ...] = ()
    failure_class: str = ""
    rollback_status: str = "not_required"
    next_action: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "raphael.upgrade_report.v1",
            "status": self.status,
            "raphael_version": self.raphael_version,
            "phases": [dict(item) for item in self.phases],
            "failure_class": self.failure_class,
            "rollback_status": self.rollback_status,
            "next_action": self.next_action,
        }


def run_upgrade_transaction(
    manifest: UpgradeManifest,
    *,
    payload: bytes,
    host: UpgradeHost,
    hermes_version: str,
    snapshot_id: str,
    dry_run: bool = False,
    check_only: bool = False,
) -> UpgradeReport:
    validation_error = _validate_upgrade(
        manifest,
        payload=payload,
        hermes_version=hermes_version,
    )
    if validation_error:
        return UpgradeReport(
            status="blocked",
            raphael_version=manifest.raphael_version,
            failure_class=validation_error,
            next_action="Use a trusted Raphael release compatible with this runtime.",
        )
    if check_only:
        try:
            raw = host.check_phase("preflight", manifest)
            record = dict(raw) if isinstance(raw, Mapping) else {}
            record.setdefault("phase", "preflight")
            record.setdefault("status", "passed")
            if record.get("status") != "passed":
                raise RuntimeError("preflight check did not pass")
        except Exception:
            return UpgradeReport(
                status="blocked",
                raphael_version=manifest.raphael_version,
                failure_class="check_preflight_failed",
                next_action="Run Raphael Edition on a supported host runtime.",
            )
        return UpgradeReport(
            status="compatible",
            raphael_version=manifest.raphael_version,
            phases=(record,),
        )
    if dry_run:
        records: list[Mapping[str, Any]] = []
        for phase in UPGRADE_PHASES:
            try:
                raw = host.check_phase(phase, manifest)
                record = dict(raw) if isinstance(raw, Mapping) else {}
                record.setdefault("phase", phase)
                record.setdefault("status", "passed")
                if record.get("status") != "passed":
                    raise RuntimeError(f"dry-run phase returned {record.get('status')!r}")
                records.append(record)
            except Exception as exc:
                return UpgradeReport(
                    status="blocked",
                    raphael_version=manifest.raphael_version,
                    phases=tuple(records),
                    failure_class=f"dry_run_{phase}_failed",
                    next_action=f"Fix the {phase} preflight before upgrading: {type(exc).__name__}",
                )
        return UpgradeReport(
            status="dry_run_ready",
            raphael_version=manifest.raphael_version,
            phases=tuple(records),
        )

    records: list[Mapping[str, Any]] = []
    snapshot_complete = False
    for phase in UPGRADE_PHASES:
        try:
            raw = host.run_phase(phase, manifest)
            record = dict(raw) if isinstance(raw, Mapping) else {}
            record.setdefault("phase", phase)
            record.setdefault("status", "passed")
            records.append(record)
            if record.get("status") != "passed":
                return _failed_phase_report(
                    host,
                    snapshot_id=snapshot_id,
                    manifest=manifest,
                    records=records,
                    failed_phase=phase,
                    snapshot_complete=snapshot_complete,
                )
            if phase == "snapshot":
                snapshot_complete = True
        except Exception as exc:
            records.append(
                {
                    "phase": phase,
                    "status": "failed",
                    "error_class": type(exc).__name__,
                }
            )
            return _failed_phase_report(
                host,
                snapshot_id=snapshot_id,
                manifest=manifest,
                records=records,
                failed_phase=phase,
                snapshot_complete=snapshot_complete,
            )
    return UpgradeReport(
        status="upgraded",
        raphael_version=manifest.raphael_version,
        phases=tuple(records),
    )


def _failed_phase_report(
    host: UpgradeHost,
    *,
    snapshot_id: str,
    manifest: UpgradeManifest,
    records: list[Mapping[str, Any]],
    failed_phase: str,
    snapshot_complete: bool,
) -> UpgradeReport:
    if not snapshot_complete:
        cleanup_error = ""
        try:
            host.abort()
        except Exception as exc:
            cleanup_error = f" Staging cleanup failed: {type(exc).__name__}."
        return UpgradeReport(
            status="blocked",
            raphael_version=manifest.raphael_version,
            phases=tuple(records),
            failure_class=f"{failed_phase}_failed",
            rollback_status="not_available",
            next_action=(
                "Fix the pre-snapshot failure and retry; runtime was not activated."
                + cleanup_error
            ),
        )
    try:
        rollback_result = host.rollback(snapshot_id)
    except Exception as exc:
        return UpgradeReport(
            status="rollback_failed",
            raphael_version=manifest.raphael_version,
            phases=tuple(records),
            failure_class=f"{failed_phase}_failed",
            rollback_status="failed",
            next_action=f"Manual recovery required: {type(exc).__name__}.",
        )
    if rollback_result.get("status") != "passed":
        return UpgradeReport(
            status="rollback_unverified",
            raphael_version=manifest.raphael_version,
            phases=tuple(records),
            failure_class=f"{failed_phase}_failed",
            rollback_status="restored_unverified",
            next_action="Snapshot restored; restart and verify the gateway.",
        )
    return UpgradeReport(
        status="rolled_back",
        raphael_version=manifest.raphael_version,
        phases=tuple(records),
        failure_class=f"{failed_phase}_failed",
        rollback_status="passed",
        next_action="Inspect the failed phase before retrying the upgrade.",
    )


def _validate_upgrade(
    manifest: UpgradeManifest,
    *,
    payload: bytes,
    hermes_version: str,
) -> str:
    if hashlib.sha256(payload).hexdigest() != manifest.payload_sha256:
        return "payload_digest_mismatch"
    current = current_version_contract()
    if manifest.runtime_api != current.runtime_api or manifest.state_schema != current.state_schema:
        return "incompatible_runtime"
    try:
        manifest.version_contract().assert_compatible(
            hermes_version=hermes_version,
            runtime_api=current.runtime_api,
            state_schema=current.state_schema,
        )
    except RaphaelCompatibilityError:
        return "incompatible_runtime"
    return ""


def _required_text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise UpgradeManifestError(f"{key} must be a non-empty string")
    return value.strip()


def _required_int(payload: Mapping[str, Any], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise UpgradeManifestError(f"{key} must be an integer")
    if not math.isfinite(float(value)) or value < 1:
        raise UpgradeManifestError(f"{key} must be a positive integer")
    return value


__all__ = [
    "UPGRADE_PHASES",
    "UpgradeHost",
    "UpgradeManifest",
    "UpgradeManifestError",
    "UpgradeReport",
    "run_upgrade_transaction",
]

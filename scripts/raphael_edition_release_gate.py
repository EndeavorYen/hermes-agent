#!/usr/bin/env python3
"""Build the fail-closed Raphael Edition release gate artifact."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import json
import hashlib
import math
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "raphael.edition_release.v1"
MAX_EVIDENCE_AGE = timedelta(hours=24)
PUBLIC_CLAIM = "Raphael Edition release evidence passed for the reviewed commit."
REQUIRED_ARTIFACTS = (
    "upgrade", "runtime_api", "outcomes", "opportunity", "package_install",
    "verification", "codex_review", "grok_review", "ci", "canary",
)


def build_release_gate(
    evidence: Mapping[str, Any], *, expected_head: str, now: datetime | None = None
) -> dict[str, Any]:
    current = _ensure_utc(now or datetime.now(timezone.utc))
    blockers: list[str] = []
    reviewed_head = str(evidence.get("reviewed_head") or "")
    if (
        not _valid_sha(expected_head)
        or not _valid_sha(reviewed_head)
        or reviewed_head != expected_head
    ):
        blockers.append("reviewed_head_mismatch")
    observed = _parse_datetime(evidence.get("generated_at"))
    if observed is None:
        blockers.append("evidence_timestamp_invalid")
    elif observed > current + timedelta(minutes=5) or current - observed > MAX_EVIDENCE_AGE:
        blockers.append("evidence_stale")

    upgrade = _mapping(evidence.get("upgrade"))
    if upgrade.get("transaction_passed") is not True:
        blockers.append("upgrade_transaction_failed")
    if upgrade.get("fault_injection_passed") is not True:
        blockers.append("upgrade_fault_injection_failed")
    rollback_rate = upgrade.get("rollback_success_rate")
    if not _exact_one(rollback_rate):
        blockers.append("rollback_success_rate_below_one")

    runtime_api = _mapping(evidence.get("runtime_api"))
    if runtime_api.get("compatible") is not True or runtime_api.get("version") != 1:
        blockers.append("runtime_api_incompatible")
    if runtime_api.get("state_schema") != 2:
        blockers.append("state_schema_incompatible")

    outcomes = _mapping(evidence.get("outcomes"))
    if outcomes.get("privacy_safe") is not True:
        blockers.append("outcome_privacy_gate_failed")
    if outcomes.get("confidence_sources_explicit") is not True:
        blockers.append("confidence_source_gate_failed")

    opportunity = _mapping(evidence.get("opportunity"))
    if (
        opportunity.get("mode") != "shadow"
        or opportunity.get("executed") != 0
        or opportunity.get("notified") != 0
    ):
        blockers.append("opportunity_not_shadow_only")

    if _mapping(evidence.get("package_install")).get("success") is not True:
        blockers.append("package_install_failed")
    verification = _mapping(evidence.get("verification"))
    for key in ("tests_passed", "ruff_passed", "diff_hygiene"):
        if verification.get(key) is not True:
            blockers.append(f"verification_{key}_failed")
    for name in ("codex_review", "grok_review"):
        review = _mapping(evidence.get(name))
        if (
            review.get("verdict") != "pass"
            or review.get("blocking_findings") != 0
            or review.get("reviewed_head") != expected_head
        ):
            blockers.append(f"{name}_missing_or_failed")

    ci = _mapping(evidence.get("ci"))
    if ci.get("conclusion") != "success" or ci.get("reviewed_head") != expected_head:
        blockers.append("ci_missing_or_failed")
    canary = _mapping(evidence.get("canary"))
    if (
        canary.get("passed") is not True
        or canary.get("runtime_sha") != expected_head
        or canary.get("reviewed_head") != expected_head
    ):
        blockers.append("canary_missing_or_failed")
    blockers.extend(_artifact_blockers(evidence, expected_head=expected_head))

    blockers = list(dict.fromkeys(blockers))
    ready = not blockers
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": current.isoformat(),
        "reviewed_head": reviewed_head,
        "status": "raphael_edition_ready" if ready else "blocked",
        "blocking_reasons": blockers,
        "public_claim": PUBLIC_CLAIM if ready else "",
        "scope": "upgrade_runtime_api_outcomes_shadow_opportunity",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--now", default="")
    parser.add_argument("--expected-head", required=True)
    args = parser.parse_args(argv)
    try:
        raw = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            raise ValueError("evidence root must be an object")
        now = _parse_datetime(args.now) if args.now else None
        if args.now and now is None:
            raise ValueError("--now must be ISO-8601")
        report = build_release_gate(raw, now=now, expected_head=args.expected_head)
    except Exception as exc:
        report = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "reviewed_head": str(args.expected_head or ""),
            "status": "blocked",
            "blocking_reasons": ["evidence_load_failed"],
            "public_claim": "",
            "scope": "upgrade_runtime_api_outcomes_shadow_opportunity",
            "error_class": type(exc).__name__,
        }
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0 if report["status"] == "raphael_edition_ready" else 1


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _exact_one(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) == 1.0
    )


def _valid_sha(value: str) -> bool:
    return len(value) == 40 and all(char in "0123456789abcdef" for char in value)


def _artifact_blockers(
    evidence: Mapping[str, Any], *, expected_head: str
) -> list[str]:
    blockers = []
    artifacts = _mapping(evidence.get("artifacts"))
    for name in REQUIRED_ARTIFACTS:
        descriptor = _mapping(artifacts.get(name))
        path_text = descriptor.get("path")
        expected_digest = descriptor.get("sha256")
        if not isinstance(path_text, str) or not isinstance(expected_digest, str):
            blockers.append(f"artifact_{name}_missing")
            continue
        path = Path(path_text).expanduser()
        if not path.is_file():
            blockers.append(f"artifact_{name}_missing")
            continue
        actual_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_digest != expected_digest:
            blockers.append(f"artifact_{name}_digest_mismatch")
            continue
        try:
            artifact_payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            blockers.append(f"artifact_{name}_invalid")
            continue
        source_payload = evidence.get(name)
        if artifact_payload != source_payload:
            blockers.append(f"artifact_{name}_content_mismatch")
        if isinstance(artifact_payload, Mapping):
            artifact_head = artifact_payload.get("reviewed_head")
            if artifact_head != expected_head:
                blockers.append(f"artifact_{name}_head_mismatch")
    return blockers


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _ensure_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


if __name__ == "__main__":
    raise SystemExit(main())

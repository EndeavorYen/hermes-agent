#!/usr/bin/env python3
"""Build the fail-closed Raphael Edition release gate artifact."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "raphael.edition_release.v1"
MAX_EVIDENCE_AGE = timedelta(hours=24)
PUBLIC_CLAIM = "Raphael Edition upgrade and shadow intelligence slice is ready."


def build_release_gate(
    evidence: Mapping[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    current = _ensure_utc(now or datetime.now(timezone.utc))
    blockers: list[str] = []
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
        if review.get("verdict") != "pass" or review.get("blocking_findings") != 0:
            blockers.append(f"{name}_missing_or_failed")

    blockers = list(dict.fromkeys(blockers))
    ready = not blockers
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": current.isoformat(),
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
    args = parser.parse_args(argv)
    try:
        raw = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            raise ValueError("evidence root must be an object")
        now = _parse_datetime(args.now) if args.now else None
        if args.now and now is None:
            raise ValueError("--now must be ISO-8601")
        report = build_release_gate(raw, now=now)
    except Exception as exc:
        report = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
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

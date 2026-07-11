from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json


NOW = datetime(2026, 7, 12, 2, 0, tzinfo=timezone.utc)
HEAD = "a" * 40


def _passing_evidence(tmp_path):
    evidence = {
        "generated_at": NOW.isoformat(),
        "reviewed_head": HEAD,
        "upgrade": {
            "transaction_passed": True,
            "fault_injection_passed": True,
            "rollback_success_rate": 1.0,
            "reviewed_head": HEAD,
        },
        "runtime_api": {
            "compatible": True, "version": 1, "state_schema": 2,
            "reviewed_head": HEAD,
        },
        "outcomes": {
            "privacy_safe": True, "confidence_sources_explicit": True,
            "reviewed_head": HEAD,
        },
        "opportunity": {
            "mode": "shadow", "executed": 0, "notified": 0,
            "reviewed_head": HEAD,
        },
        "package_install": {"success": True, "reviewed_head": HEAD},
        "verification": {"tests_passed": True, "ruff_passed": True, "diff_hygiene": True, "reviewed_head": HEAD},
        "codex_review": {"verdict": "pass", "blocking_findings": 0, "reviewed_head": HEAD},
        "grok_review": {"verdict": "pass", "blocking_findings": 0, "reviewed_head": HEAD},
        "ci": {"conclusion": "success", "reviewed_head": HEAD},
        "canary": {"passed": True, "runtime_sha": HEAD, "reviewed_head": HEAD},
    }
    artifacts = {}
    for name in (
        "upgrade", "runtime_api", "outcomes", "opportunity", "package_install",
        "verification", "codex_review", "grok_review", "ci", "canary",
    ):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(evidence[name], sort_keys=True), encoding="utf-8")
        artifacts[name] = {
            "path": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    evidence["artifacts"] = artifacts
    return evidence


def test_release_gate_passes_complete_fresh_evidence(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    report = build_release_gate(_passing_evidence(tmp_path), now=NOW, expected_head=HEAD)

    assert report["status"] == "raphael_edition_ready"
    assert report["blocking_reasons"] == []
    assert report["public_claim"] == "Raphael Edition release evidence passed for the reviewed commit."


def test_release_gate_fails_closed_for_missing_review(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence(tmp_path)
    del evidence["grok_review"]

    report = build_release_gate(evidence, now=NOW, expected_head=HEAD)

    assert report["status"] == "blocked"
    assert "grok_review_missing_or_failed" in report["blocking_reasons"]


def test_release_gate_blocks_non_shadow_or_executed_opportunity(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence(tmp_path)
    evidence["opportunity"] = {"mode": "active", "executed": 1, "notified": 1}

    report = build_release_gate(evidence, now=NOW, expected_head=HEAD)

    assert "opportunity_not_shadow_only" in report["blocking_reasons"]


def test_release_gate_blocks_incomplete_rollback_fault_injection(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence(tmp_path)
    evidence["upgrade"]["fault_injection_passed"] = False
    evidence["upgrade"]["rollback_success_rate"] = 0.99

    report = build_release_gate(evidence, now=NOW, expected_head=HEAD)

    assert "upgrade_fault_injection_failed" in report["blocking_reasons"]
    assert "rollback_success_rate_below_one" in report["blocking_reasons"]


def test_release_gate_blocks_stale_or_malformed_evidence(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    stale = _passing_evidence(tmp_path)
    stale["generated_at"] = (NOW - timedelta(hours=25)).isoformat()
    malformed = _passing_evidence(tmp_path)
    malformed["generated_at"] = "not-a-time"

    assert "evidence_stale" in build_release_gate(stale, now=NOW, expected_head=HEAD)["blocking_reasons"]
    assert "evidence_timestamp_invalid" in build_release_gate(malformed, now=NOW, expected_head=HEAD)["blocking_reasons"]


def test_cli_writes_stable_json_and_creates_parent(tmp_path):
    from scripts.raphael_edition_release_gate import main

    evidence_path = tmp_path / "evidence.json"
    output_path = tmp_path / "nested" / "gate.json"
    evidence_path.write_text(json.dumps(_passing_evidence(tmp_path)), encoding="utf-8")

    exit_code = main(
        ["--evidence", str(evidence_path), "--output", str(output_path), "--now", NOW.isoformat(), "--expected-head", HEAD]
    )

    assert exit_code == 0
    assert json.loads(output_path.read_text())["status"] == "raphael_edition_ready"


def test_release_gate_rejects_head_mismatch_ci_canary_or_artifact_tamper(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence(tmp_path)
    evidence["reviewed_head"] = "b" * 40
    evidence["ci"]["conclusion"] = "failure"
    evidence["canary"]["passed"] = False
    artifact = tmp_path / "grok_review.json"
    artifact.write_text("tampered", encoding="utf-8")

    blockers = build_release_gate(evidence, now=NOW, expected_head=HEAD)["blocking_reasons"]

    assert "reviewed_head_mismatch" in blockers
    assert "ci_missing_or_failed" in blockers
    assert "canary_missing_or_failed" in blockers
    assert "artifact_grok_review_digest_mismatch" in blockers


def test_release_gate_rejects_tampered_core_contract_artifact(tmp_path):
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence(tmp_path)
    (tmp_path / "upgrade.json").write_text("tampered", encoding="utf-8")

    blockers = build_release_gate(
        evidence, now=NOW, expected_head=HEAD
    )["blocking_reasons"]

    assert "artifact_upgrade_digest_mismatch" in blockers

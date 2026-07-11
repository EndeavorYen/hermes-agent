from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json


NOW = datetime(2026, 7, 12, 2, 0, tzinfo=timezone.utc)


def _passing_evidence():
    return {
        "generated_at": NOW.isoformat(),
        "upgrade": {
            "transaction_passed": True,
            "fault_injection_passed": True,
            "rollback_success_rate": 1.0,
        },
        "runtime_api": {"compatible": True, "version": 1, "state_schema": 2},
        "outcomes": {"privacy_safe": True, "confidence_sources_explicit": True},
        "opportunity": {"mode": "shadow", "executed": 0, "notified": 0},
        "package_install": {"success": True},
        "verification": {"tests_passed": True, "ruff_passed": True, "diff_hygiene": True},
        "codex_review": {"verdict": "pass", "blocking_findings": 0},
        "grok_review": {"verdict": "pass", "blocking_findings": 0},
    }


def test_release_gate_passes_complete_fresh_evidence():
    from scripts.raphael_edition_release_gate import build_release_gate

    report = build_release_gate(_passing_evidence(), now=NOW)

    assert report["status"] == "raphael_edition_ready"
    assert report["blocking_reasons"] == []
    assert report["public_claim"] == "Raphael Edition upgrade and shadow intelligence slice is ready."


def test_release_gate_fails_closed_for_missing_review():
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence()
    del evidence["grok_review"]

    report = build_release_gate(evidence, now=NOW)

    assert report["status"] == "blocked"
    assert "grok_review_missing_or_failed" in report["blocking_reasons"]


def test_release_gate_blocks_non_shadow_or_executed_opportunity():
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence()
    evidence["opportunity"] = {"mode": "active", "executed": 1, "notified": 1}

    report = build_release_gate(evidence, now=NOW)

    assert "opportunity_not_shadow_only" in report["blocking_reasons"]


def test_release_gate_blocks_incomplete_rollback_fault_injection():
    from scripts.raphael_edition_release_gate import build_release_gate

    evidence = _passing_evidence()
    evidence["upgrade"]["fault_injection_passed"] = False
    evidence["upgrade"]["rollback_success_rate"] = 0.99

    report = build_release_gate(evidence, now=NOW)

    assert "upgrade_fault_injection_failed" in report["blocking_reasons"]
    assert "rollback_success_rate_below_one" in report["blocking_reasons"]


def test_release_gate_blocks_stale_or_malformed_evidence():
    from scripts.raphael_edition_release_gate import build_release_gate

    stale = _passing_evidence()
    stale["generated_at"] = (NOW - timedelta(hours=25)).isoformat()
    malformed = _passing_evidence()
    malformed["generated_at"] = "not-a-time"

    assert "evidence_stale" in build_release_gate(stale, now=NOW)["blocking_reasons"]
    assert "evidence_timestamp_invalid" in build_release_gate(malformed, now=NOW)["blocking_reasons"]


def test_cli_writes_stable_json_and_creates_parent(tmp_path):
    from scripts.raphael_edition_release_gate import main

    evidence_path = tmp_path / "evidence.json"
    output_path = tmp_path / "nested" / "gate.json"
    evidence_path.write_text(json.dumps(_passing_evidence()), encoding="utf-8")

    exit_code = main(
        ["--evidence", str(evidence_path), "--output", str(output_path), "--now", NOW.isoformat()]
    )

    assert exit_code == 0
    assert json.loads(output_path.read_text())["status"] == "raphael_edition_ready"

from __future__ import annotations

import math

import pytest


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("expected_value", math.nan),
        ("confidence", math.inf),
        ("confidence", True),
        ("risk", "R9"),
        ("confidence_source", "magic"),
    ],
)
def test_strategy_candidate_rejects_malformed_values(field, value):
    from agent.raphael.outcomes import StrategyCandidate

    payload = {
        "strategy": "plan_execute_verify",
        "expected_value": 0.7,
        "confidence": 0.6,
        "confidence_source": "heuristic",
        "cost": "medium",
        "risk": "R1",
        "reversible": True,
    }
    payload[field] = value

    with pytest.raises(ValueError, match=field):
        StrategyCandidate.from_mapping(payload)


def test_outcome_ledger_redacts_private_values_and_summarizes(monkeypatch, tmp_path):
    from agent.raphael.outcomes import (
        DecisionOutcome,
        append_outcome,
        read_outcomes,
        summarize_outcomes,
    )

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    append_outcome(
        DecisionOutcome(
            outcome_id="outcome-1",
            turn_id="turn-1",
            mission_id="mission-1",
            completed=True,
            corrected=False,
            reopened=False,
            proof_valid=True,
            latency_ms=120,
            cost_units=1.5,
            metadata={"artifact": "/private/tmp/secret.png", "token": "sk-secret"},
        )
    )
    append_outcome(
        DecisionOutcome(
            outcome_id="outcome-2",
            turn_id="turn-2",
            mission_id="mission-1",
            completed=False,
            corrected=True,
            reopened=True,
            proof_valid=False,
            latency_ms=80,
            cost_units=0.5,
        )
    )

    records = read_outcomes()
    summary = summarize_outcomes(records)

    assert len(records) == 2
    assert "/private/tmp" not in str(records)
    assert "sk-secret" not in str(records)
    assert summary == {
        "sample_count": 2,
        "completion_rate": 0.5,
        "correction_rate": 0.5,
        "reopen_rate": 0.5,
        "proof_valid_rate": 0.5,
        "average_latency_ms": 100.0,
        "total_cost_units": 2.0,
    }


def test_outcome_rejects_negative_or_non_finite_metrics():
    from agent.raphael.outcomes import DecisionOutcome

    with pytest.raises(ValueError, match="latency_ms"):
        DecisionOutcome(
            outcome_id="outcome-1",
            turn_id="turn-1",
            mission_id="",
            completed=False,
            corrected=False,
            reopened=False,
            proof_valid=False,
            latency_ms=-1,
            cost_units=0,
        )


def test_calibrated_confidence_requires_minimum_outcome_samples():
    from agent.raphael.outcomes import StrategyCandidate

    payload = {
        "strategy": "challenger",
        "expected_value": 0.8,
        "confidence": 0.7,
        "confidence_source": "calibrated",
        "calibration_samples": 0,
        "cost": "low",
        "risk": "R0",
        "reversible": True,
    }

    with pytest.raises(ValueError, match="calibration_samples"):
        StrategyCandidate.from_mapping(payload)

    payload["calibration_samples"] = 20
    assert StrategyCandidate.from_mapping(payload).calibration_samples == 20


def test_malformed_outcome_rows_do_not_inflate_summary(monkeypatch, tmp_path):
    from agent.raphael.outcomes import (
        DecisionOutcome,
        append_outcome,
        get_outcomes_path,
        read_outcomes,
        summarize_outcomes,
    )

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    path = get_outcomes_path()
    path.parent.mkdir(parents=True)
    path.write_text('{"completed":true,"latency_ms":"bad"}\n', encoding="utf-8")
    append_outcome(
        DecisionOutcome(
            outcome_id="valid", turn_id="turn-valid", mission_id="",
            completed=True, corrected=False, reopened=False, proof_valid=True,
            latency_ms=10, cost_units=1,
        )
    )

    records = read_outcomes()

    assert len(records) == 1
    assert summarize_outcomes(records)["sample_count"] == 1


def test_outcome_redacts_macos_temp_paths_and_free_text_secrets():
    from agent.raphael.outcomes import DecisionOutcome

    payload = DecisionOutcome(
        outcome_id="privacy", turn_id="turn-privacy", mission_id="",
        completed=False, corrected=False, reopened=False, proof_valid=False,
        latency_ms=0, cost_units=0,
        metadata={"note": "see /var/folders/abc/result and sk-live-secret"},
    ).to_dict()

    assert "/var/folders" not in str(payload)
    assert "sk-live-secret" not in str(payload)


def test_outcome_redacts_private_values_from_identity_fields():
    from agent.raphael.outcomes import DecisionOutcome

    payload = DecisionOutcome(
        outcome_id="outcome-sk-live-secret",
        turn_id="/var/folders/private/turn",
        mission_id="mission-sk-live-secret",
        completed=False, corrected=False, reopened=False, proof_valid=False,
        latency_ms=0, cost_units=0,
    ).to_dict()

    assert "/var/folders" not in str(payload)
    assert "sk-live-secret" not in str(payload)

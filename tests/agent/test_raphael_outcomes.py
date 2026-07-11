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

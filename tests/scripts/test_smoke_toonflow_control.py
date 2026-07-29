from __future__ import annotations

import json

import pytest

from plugins.toonflow_control.client import ToonflowControlError
from scripts import smoke_toonflow_control as smoke


def test_embedded_fake_smoke_is_no_spend_and_contract_only(capsys):
    exit_code = smoke.main(["--fake-server", "--no-spend"])
    assert exit_code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "ok"
    assert result["contract_version"] == "1.0"
    assert result["state"] == "succeeded"
    assert result["provider_requests"] == 0
    assert result["acceptance_proof"] == {
        "proof_id": "hermes_supervised",
        "passed": True,
        "evidence_class": "fixture",
        "billing_class": "not_applicable",
        "toonflow_contract_version": "1.0",
    }
    assert result["paths"] == [
        "/control/v1/capabilities",
        "/control/v1/projects",
        "/control/v1/runs",
        "/control/v1/runs/fake-run-1",
    ]
    assert "bridge_job_id" not in json.dumps(result)


def test_no_spend_rejects_server_without_fake_execution_evidence():
    class Client:
        def capabilities(self):
            return {
                "contract_version": "1.0",
                "operations": ["generate_shots"],
                "route_profiles": ["image.standard"],
            }

    with pytest.raises(ToonflowControlError) as caught:
        smoke.run_smoke(Client(), no_spend=True)
    assert caught.value.failure_class == "no_spend_not_proven"


def test_smoke_rejects_internal_or_billing_fields():
    with pytest.raises(ToonflowControlError) as caught:
        smoke.assert_public_response(
            {"run_id": "run-1", "billing_credentials": "secret"}
        )
    assert caught.value.failure_class == "boundary_violation"


def test_story_delivery_proof_requires_terminal_film_and_tracker_delivery():
    proof = smoke.build_story_delivery_proof(
        {
            "run_id": "run-42",
            "project_id": 42,
            "state": "succeeded",
            "shot_ids": [1, 2, 3, 4, 5],
            "artifacts": [
                {
                    "owner_type": "video",
                    "owner_id": owner_id,
                    "artifact_id": f"video-{owner_id}",
                    "sha256": f"{owner_id % 10}" * 64,
                }
                for owner_id in range(10, 20)
            ],
            "film": {
                "output_path": "/private/tmp/selected-film.mp4",
                "sha256": "f" * 64,
                "duration_seconds": 30,
            },
        },
        {
            "run_id": "run-42",
            "project_id": 42,
            "delivery_state": "delivered",
            "delivery_receipt": "receipt-42",
            "selected_sha256": "f" * 64,
        },
    )

    assert proof == {
        "proof_id": "hermes_supervised",
        "passed": True,
        "evidence_class": "live",
        "billing_class": "not_applicable",
        "run_id": "run-42",
        "project_id": 42,
        "shot_count": 5,
        "candidate_count": 10,
        "duration_seconds": 30,
        "artifact_sha256": "f" * 64,
        "delivery_state": "delivered",
        "delivery_receipt": "receipt-42",
        "toonflow_contract_version": "1.0",
    }


@pytest.mark.parametrize(
    "mutation",
    [
        lambda run, tracking: run.update({"shot_ids": [1, 2, 3, 4]}),
        lambda run, tracking: run["film"].update(
            {"duration_seconds": 24}
        ),
        lambda run, tracking: tracking.update(
            {"delivery_state": "delivery_pending"}
        ),
        lambda run, tracking: tracking.update(
            {"selected_sha256": "e" * 64}
        ),
    ],
)
def test_story_delivery_proof_fails_closed_on_incomplete_evidence(
    mutation,
):
    run = {
        "contract_version": "1.0",
        "run_id": "run-42",
        "project_id": 42,
        "state": "succeeded",
        "shot_ids": [1, 2, 3, 4, 5],
        "artifacts": [
            {"owner_type": "video"}
            for _ in range(10)
        ],
        "film": {
            "sha256": "f" * 64,
            "duration_seconds": 30,
        },
    }
    tracking = {
        "run_id": "run-42",
        "project_id": 42,
        "delivery_state": "delivered",
        "delivery_receipt": "receipt-42",
        "selected_sha256": "f" * 64,
    }
    mutation(run, tracking)

    with pytest.raises(
        ToonflowControlError,
        match="complete story-film delivery proof",
    ):
        smoke.build_story_delivery_proof(run, tracking)

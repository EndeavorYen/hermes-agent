#!/usr/bin/env python3
"""No-spend contract smoke for the Hermes Toonflow control plugin."""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator

from plugins.toonflow_control.client import (
    ToonflowControlClient,
    ToonflowControlError,
)

_TERMINAL_STATES = {"succeeded", "failed", "cancelled"}
_FORBIDDEN_RESPONSE_KEYS = (
    "bridge_job",
    "provider",
    "model_id",
    "api_key",
    "billing",
    "credential",
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def assert_public_response(value: object) -> None:
    """Reject internal orchestration and spend-bearing response fields."""

    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).lower()
            if any(marker in normalized for marker in _FORBIDDEN_RESPONSE_KEYS):
                raise ToonflowControlError(
                    "The control response crossed the external boundary.",
                    failure_class="boundary_violation",
                )
            assert_public_response(item)
    elif isinstance(value, list):
        for item in value:
            assert_public_response(item)


def build_story_delivery_proof(
    run: dict[str, Any],
    tracking: Any,
) -> dict[str, Any]:
    """Build a fail-closed, privacy-safe live story delivery proof."""

    assert_public_response(run)
    film = run.get("film")
    artifacts = run.get("artifacts")
    shot_ids = run.get("shot_ids")
    run_id = str(run.get("run_id") or "")
    project_id = int(run.get("project_id") or 0)
    delivery_state = str(
        _tracking_value(tracking, "delivery_state") or ""
    )
    delivery_receipt = str(
        _tracking_value(tracking, "delivery_receipt") or ""
    )
    selected_sha256 = str(
        _tracking_value(tracking, "selected_sha256") or ""
    )
    tracking_run_id = str(
        _tracking_value(tracking, "run_id") or ""
    )
    tracking_project_id = int(
        _tracking_value(tracking, "project_id") or 0
    )
    film_sha256 = (
        str(film.get("sha256") or "")
        if isinstance(film, dict)
        else ""
    )
    duration_seconds = (
        float(film.get("duration_seconds") or 0)
        if isinstance(film, dict)
        else 0.0
    )
    candidate_count = (
        sum(
            1
            for artifact in artifacts
            if isinstance(artifact, dict)
            and artifact.get("owner_type") == "video"
        )
        if isinstance(artifacts, list)
        else 0
    )
    complete = (
        run.get("state") == "succeeded"
        and run_id
        and project_id > 0
        and tracking_run_id == run_id
        and tracking_project_id == project_id
        and isinstance(shot_ids, list)
        and len(shot_ids) == 5
        and candidate_count == 10
        and _SHA256.fullmatch(film_sha256)
        and duration_seconds == 30
        and delivery_state == "delivered"
        and bool(delivery_receipt)
        and selected_sha256 == film_sha256
    )
    if not complete:
        raise ToonflowControlError(
            "Unable to build a complete story-film delivery proof.",
            failure_class="proof_incomplete",
        )
    return {
        "proof_id": "hermes_supervised",
        "passed": True,
        "evidence_class": "live",
        "billing_class": "not_applicable",
        "run_id": run_id,
        "project_id": project_id,
        "shot_count": len(shot_ids),
        "candidate_count": candidate_count,
        "duration_seconds": int(duration_seconds),
        "artifact_sha256": film_sha256,
        "delivery_state": delivery_state,
        "delivery_receipt": delivery_receipt,
        "toonflow_contract_version": str(
            run.get("contract_version") or "1.0"
        ),
    }


def _tracking_value(tracking: Any, field: str) -> Any:
    if isinstance(tracking, dict):
        value = tracking.get(field)
    else:
        value = getattr(tracking, field, None)
    return getattr(value, "value", value)


def run_smoke(
    client: Any,
    *,
    no_spend: bool,
    poll_interval: float = 0.01,
    max_polls: int = 5,
) -> dict[str, Any]:
    capabilities = client.capabilities()
    assert_public_response(capabilities)
    if capabilities.get("contract_version") != "1.0":
        raise ToonflowControlError(
            "Control Contract 1.0 is required.",
            failure_class="contract_mismatch",
        )
    if no_spend and capabilities.get("execution_mode") != "fake":
        raise ToonflowControlError(
            "The server did not prove fake execution for a no-spend smoke.",
            failure_class="no_spend_not_proven",
            user_action="Use --fake-server or an accepted fake-control fixture.",
        )
    if "generate_shots" not in capabilities.get("operations", []):
        raise ToonflowControlError(
            "The fake control operation is unavailable.",
            failure_class="capability_unavailable",
        )
    if "image.standard" not in capabilities.get("route_profiles", []):
        raise ToonflowControlError(
            "The fake control route is unavailable.",
            failure_class="capability_unavailable",
        )

    project = client.create_project(
        {
            "name": "Hermes no-spend control smoke",
            "image_route_profile": "image.standard",
        }
    )
    assert_public_response(project)
    run = client.create_run(
        {
            "idempotency_key": "hermes-no-spend-smoke-1",
            "project_id": project["project_id"],
            "operation": "generate_shots",
            "route_profile": "image.standard",
            "shot_ids": [1],
            "prompt": "Contract fixture only.",
        }
    )
    assert_public_response(run)

    for _ in range(max_polls):
        if run.get("state") in _TERMINAL_STATES:
            break
        time.sleep(poll_interval)
        run = client.get_run(str(run["run_id"]))
        assert_public_response(run)
    if run.get("state") != "succeeded":
        raise ToonflowControlError(
            "The no-spend control run did not succeed.",
            failure_class="smoke_failed",
            retryable=run.get("state") not in _TERMINAL_STATES,
        )
    return {
        "status": "ok",
        "contract_version": capabilities["contract_version"],
        "run_id": run["run_id"],
        "state": run["state"],
    }


@contextmanager
def embedded_fake_control_server() -> Iterator[tuple[str, str, dict[str, Any]]]:
    token = "hermes-no-spend-fixture-token"
    state: dict[str, Any] = {"paths": [], "provider_requests": 0}

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("X-Contract-Version", "1.0")
            self.end_headers()
            self.wfile.write(encoded)

        def _handle(self) -> None:
            state["paths"].append(self.path)
            if self.headers.get("Authorization") != f"Bearer {token}":
                self._reply(
                    401,
                    {
                        "contract_version": "1.0",
                        "error": {
                            "code": "unauthorized",
                            "message": "Unauthorized.",
                            "retryable": False,
                        },
                    },
                )
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length)) if length else {}
            if self.path == "/control/v1/capabilities":
                self._reply(
                    200,
                    {
                        "contract_version": "1.0",
                        "execution_mode": "fake",
                        "operations": ["generate_shots"],
                        "route_profiles": ["image.standard"],
                    },
                )
            elif self.path == "/control/v1/projects":
                assert body["image_route_profile"] == "image.standard"
                self._reply(
                    201,
                    {"contract_version": "1.0", "project_id": 1},
                )
            elif self.path == "/control/v1/runs":
                assert body["idempotency_key"] == "hermes-no-spend-smoke-1"
                self._reply(202, _fake_run("processing"))
            elif self.path == "/control/v1/runs/fake-run-1":
                self._reply(200, _fake_run("succeeded"))
            else:
                self._reply(
                    404,
                    {
                        "contract_version": "1.0",
                        "error": {
                            "code": "not_found",
                            "message": "Not found.",
                            "retryable": False,
                        },
                    },
                )

        do_GET = _handle
        do_POST = _handle

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", token, state
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _fake_run(state: str) -> dict[str, Any]:
    return {
        "contract_version": "1.0",
        "run_id": "fake-run-1",
        "project_id": 1,
        "operation": "generate_shots",
        "route_profile": "image.standard",
        "shot_ids": [1],
        "state": state,
        "artifacts": (
            [
                {
                    "owner_type": "image",
                    "owner_id": 1,
                    "artifact_id": "fake-artifact-1",
                    "sha256": "a" * 64,
                    "mime_type": "image/png",
                    "composition_kind": "single",
                    "state": "selected",
                }
            ]
            if state == "succeeded"
            else []
        ),
        "created_at": 1,
        "updated_at": 2,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get(
            "TOONFLOW_CONTROL_URL",
            "http://127.0.0.1:10588",
        ),
    )
    parser.add_argument("--no-spend", action="store_true")
    parser.add_argument(
        "--fake-server",
        action="store_true",
        help="Run against an embedded contract fixture that cannot generate media.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.fake_server:
        with embedded_fake_control_server() as (url, token, state):
            result = run_smoke(
                ToonflowControlClient(base_url=url, token=token),
                no_spend=args.no_spend,
            )
            result["paths"] = state["paths"]
            result["provider_requests"] = state["provider_requests"]
            result["acceptance_proof"] = {
                "proof_id": "hermes_supervised",
                "passed": True,
                "evidence_class": "fixture",
                "billing_class": "not_applicable",
                "toonflow_contract_version": result[
                    "contract_version"
                ],
            }
    else:
        result = run_smoke(
            ToonflowControlClient(base_url=args.base_url),
            no_spend=args.no_spend,
        )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

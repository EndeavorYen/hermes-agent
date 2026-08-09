from pathlib import Path

import pytest


CATALOG = {
    "codex-session-continuity": {
        "test_path": "tests/agent/transports/test_codex_app_server_session.py",
        "status": "present",
    },
    "memory-boundary": {
        "test_path": "tests/agent/test_memory_boundary_commit.py",
        "status": "present",
    },
    "cron-heartbeat": {
        "test_path": "tests/cron/test_script_claim_heartbeat.py",
        "status": "present",
    },
    "slack-current-media": {
        "test_path": "tests/tools/test_slack_send_message_media.py",
        "status": "present",
    },
    "external-turn-control": {
        "test_path": "tests/agent/test_turn_control_contract.py",
        "status": "planned",
    },
    "visual-agent-mode": {
        "test_path": "tests/visual/test_agent_mode_handoff.py",
        "status": "planned",
    },
    "story-video": {
        "test_path": "tests/plugins/story_video/test_production_runner.py",
        "status": "planned",
    },
    "toonflow-control": {
        "test_path": "tests/plugins/toonflow_control/test_tools.py",
        "status": "planned",
    },
}

PLANNED_LOCAL_CONTRACTS = {
    "external-turn-control",
    "visual-agent-mode",
    "story-video",
    "toonflow-control",
}


@pytest.mark.parametrize("contract_id", sorted(CATALOG))
def test_current_contract_has_non_empty_test_path(contract_id):
    assert CATALOG[contract_id]["test_path"]


@pytest.mark.parametrize("contract_id", sorted(CATALOG))
def test_current_contract_test_status_is_actionable(contract_id):
    entry = CATALOG[contract_id]
    if entry["status"] == "present":
        assert Path(entry["test_path"]).is_file()
    else:
        assert entry["status"] == "planned"
        assert contract_id in PLANNED_LOCAL_CONTRACTS


def test_only_enumerated_local_contracts_are_planned():
    assert {
        contract_id
        for contract_id, entry in CATALOG.items()
        if entry["status"] == "planned"
    } == PLANNED_LOCAL_CONTRACTS

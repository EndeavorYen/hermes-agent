from pathlib import Path

import pytest


CATALOG = {
    "branch-governance": {
        "test_path": "tests/scripts/test_hermes_upgrade_inventory.py",
        "status": "present",
    },
    "privacy-gates": {
        "test_path": "tests/agent/test_file_safety.py",
        "status": "present",
    },
    "provider-profiles": {
        "test_path": "tests/providers/test_provider_profiles.py",
        "status": "present",
    },
    "codex-session-continuity": {
        "test_path": "tests/agent/transports/test_codex_app_server_session.py",
        "status": "present",
    },
    "memory-boundary": {
        "test_path": "tests/agent/test_memory_boundary_commit.py",
        "status": "present",
    },
    "goal-continuation": {
        "test_path": "tests/gateway/test_goal_verdict_send.py",
        "status": "present",
    },
    "turn-finalization": {
        "test_path": "tests/tui_gateway/test_finalize_session_persist.py",
        "status": "present",
    },
    "approval-and-redirect": {
        "test_path": "tests/acp/test_approval_isolation.py",
        "status": "present",
    },
    "gateway-readiness-and-drain": {
        "test_path": "tests/gateway/test_readiness.py",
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
    "slack-visual-reference-intake": {
        "test_path": "tests/gateway/test_visual_reference_context.py",
        "status": "present",
    },
    "restart-redelivery-dedupe": {
        "test_path": "tests/gateway/test_delivery_ledger.py",
        "status": "present",
    },
    "external-turn-control": {
        "test_path": "tests/agent/test_turn_control_contract.py",
        "status": "present",
    },
    "visual-agent-mode": {
        "test_path": "tests/visual/test_contract.py",
        "status": "present",
    },
    "raphael-control": {
        "test_path": "tests/agent/test_turn_control_contract.py",
        "status": "present",
    },
    "image-first-video": {
        "test_path": "tests/tools/test_video_generation_dispatch.py",
        "status": "present",
    },
    "visual-learning-audit": {
        "test_path": "tests/scripts/test_visual_scheduled_self_validation.py",
        "status": "present",
    },
    "story-video": {
        "test_path": "tests/plugins/story_video/test_visual_tool_contract.py",
        "status": "present",
    },
    "toonflow-control": {
        "test_path": "tests/plugins/toonflow_control/test_plugin.py",
        "status": "present",
    },
}

EXPECTED_CONTRACT_IDS = {
    "branch-governance",
    "privacy-gates",
    "provider-profiles",
    "codex-session-continuity",
    "memory-boundary",
    "goal-continuation",
    "turn-finalization",
    "approval-and-redirect",
    "gateway-readiness-and-drain",
    "cron-heartbeat",
    "slack-current-media",
    "slack-visual-reference-intake",
    "restart-redelivery-dedupe",
    "external-turn-control",
    "raphael-control",
    "visual-agent-mode",
    "image-first-video",
    "visual-learning-audit",
    "story-video",
    "toonflow-control",
}

PLANNED_LOCAL_CONTRACTS: set[str] = set()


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
        assert not Path(entry["test_path"]).exists()


def test_catalog_contains_each_named_task5_contract_exactly_once():
    assert set(CATALOG) == EXPECTED_CONTRACT_IDS


def test_slack_visual_reference_contract_is_present_after_task8_proof():
    assert CATALOG["slack-visual-reference-intake"] == {
        "test_path": "tests/gateway/test_visual_reference_context.py",
        "status": "present",
    }


def test_external_turn_control_is_present_after_generic_action_proof():
    assert CATALOG["external-turn-control"] == {
        "test_path": "tests/agent/test_turn_control_contract.py",
        "status": "present",
    }


def test_raphael_control_is_present_only_after_bounded_turn_control_proof():
    assert CATALOG["raphael-control"] == {
        "test_path": "tests/agent/test_turn_control_contract.py",
        "status": "present",
    }


def test_only_enumerated_local_contracts_are_planned():
    assert {
        contract_id
        for contract_id, entry in CATALOG.items()
        if entry["status"] == "planned"
    } == PLANNED_LOCAL_CONTRACTS

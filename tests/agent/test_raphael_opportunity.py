from __future__ import annotations

from datetime import datetime, timedelta, timezone
import inspect

import pytest


NOW = datetime(2026, 7, 12, 1, 0, tzinfo=timezone.utc)


def test_detects_stale_mission_as_shadow_r1_status_check():
    from agent.raphael.opportunity import OpportunityPolicy, detect_opportunities

    opportunities = detect_opportunities(
        active_mission={
            "mission_id": "mission-1",
            "goal": "ship Raphael",
            "proof_status": "pending",
            "updated_at": (NOW - timedelta(hours=25)).isoformat(),
        },
        resolved_blockers=(), recurring_failures={}, runtime_anomalies=(),
        prior_records=(), policy=OpportunityPolicy(mode="shadow"), now=NOW,
    )
    assert len(opportunities) == 1
    item = opportunities[0]
    assert item.kind == "stale_mission"
    assert item.risk == "R1"
    assert item.recommended_action == "check_mission_status"
    assert item.shadow_only is True
    assert item.expires_at > NOW


def test_detects_resolved_blocker_and_recurring_failure_with_bounded_risk():
    from agent.raphael.opportunity import OpportunityPolicy, detect_opportunities

    opportunities = detect_opportunities(
        active_mission=None,
        resolved_blockers=("provider credential restored",),
        recurring_failures={"proof_gate": 3},
        runtime_anomalies=("gateway_health_unknown",),
        prior_records=(), policy=OpportunityPolicy(mode="shadow"), now=NOW,
    )
    assert {item.kind for item in opportunities} == {
        "resolved_blocker", "recurring_failure", "runtime_anomaly"
    }
    assert {item.risk for item in opportunities} <= {"R0", "R1", "R2"}
    assert all(item.shadow_only for item in opportunities)


def test_cooldown_deduplicates_recent_opportunity():
    from agent.raphael.opportunity import OpportunityPolicy, detect_opportunities

    prior = ({"dedupe_key": "runtime_anomaly:gateway_health_unknown", "observed_at": NOW.isoformat()},)
    opportunities = detect_opportunities(
        active_mission=None, resolved_blockers=(), recurring_failures={},
        runtime_anomalies=("gateway_health_unknown",), prior_records=prior,
        policy=OpportunityPolicy(mode="shadow", cooldown_seconds=3600),
        now=NOW + timedelta(minutes=10),
    )
    assert opportunities == ()


def test_shadow_recorder_has_no_executor_or_notifier_and_rejects_active_mode(monkeypatch, tmp_path):
    from agent.raphael.opportunity import OpportunityPolicy, detect_opportunities, record_shadow_opportunities

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    params = inspect.signature(record_shadow_opportunities).parameters
    assert "executor" not in params
    assert "notifier" not in params
    opportunities = detect_opportunities(
        active_mission=None, resolved_blockers=("/private/tmp/secret restored",),
        recurring_failures={}, runtime_anomalies=(), prior_records=(),
        policy=OpportunityPolicy(mode="shadow"), now=NOW,
    )
    with pytest.raises(ValueError, match="shadow"):
        record_shadow_opportunities(opportunities, policy=OpportunityPolicy(mode="active"))
    record_shadow_opportunities(opportunities, policy=OpportunityPolicy(mode="shadow"))
    text = (tmp_path / "hermes" / "raphael" / "opportunities.jsonl").read_text()
    assert "/private/tmp" not in text


def test_goal_node_rejects_invalid_status():
    from agent.raphael.opportunity import GoalNode

    with pytest.raises(ValueError, match="status"):
        GoalNode(goal_id="goal-1", summary="ship", status="maybe", dependencies=(), blocker_ids=(), deadline=None)


def test_goal_graph_round_trips_paused_dependencies(monkeypatch, tmp_path):
    from agent.raphael.opportunity import GoalNode, read_goal_graph, write_goal_graph

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    deadline = NOW + timedelta(days=1)
    write_goal_graph(
        (
            GoalNode(
                goal_id="goal-parent",
                summary="ship Raphael",
                status="active",
                dependencies=("goal-child",),
                blocker_ids=(),
                deadline=deadline,
            ),
            GoalNode(
                goal_id="goal-child",
                summary="review /private/tmp/secret.patch",
                status="paused",
                dependencies=("/var/folders/private/dependency",),
                blocker_ids=("sk-live-secret",),
                deadline=None,
            ),
        )
    )

    graph = read_goal_graph()

    assert [node.goal_id for node in graph] == ["goal-parent", "goal-child"]
    assert graph[0].dependencies == ("goal-child",)
    assert graph[1].status == "paused"
    assert "/private/tmp" not in graph[1].summary
    assert "/var/folders" not in str(graph[1])
    assert "sk-live-secret" not in str(graph[1])


def test_opportunity_health_excludes_expired_records():
    from agent.raphael.opportunity import opportunity_health

    health = opportunity_health(
        (
            {
                "expires_at": (NOW - timedelta(seconds=1)).isoformat(),
                "executed": False,
                "notified": False,
            },
            {
                "expires_at": (NOW + timedelta(hours=1)).isoformat(),
                "executed": False,
                "notified": False,
            },
        ),
        now=NOW,
    )

    assert health == {"mode": "shadow", "recorded": 1, "executed": 0, "notified": 0}


def test_opportunity_redacts_macos_temp_paths_and_free_text_secrets():
    from agent.raphael.opportunity import OpportunityPolicy, detect_opportunities

    opportunity = detect_opportunities(
        active_mission=None,
        resolved_blockers=("read /var/folders/abc/file with sk-live-secret",),
        recurring_failures={}, runtime_anomalies=(), prior_records=(),
        policy=OpportunityPolicy(mode="shadow"), now=NOW,
    )[0].to_dict()

    assert "/var/folders" not in str(opportunity)
    assert "sk-live-secret" not in str(opportunity)


def test_direct_opportunity_serialization_redacts_dedupe_key_and_action():
    from agent.raphael.opportunity import Opportunity

    payload = Opportunity(
        opportunity_id="opportunity-direct",
        dedupe_key="resolved:/var/folders/private/sk-live-secret",
        kind="resolved_blocker", summary="safe",
        recommended_action="inspect sk-live-secret",
        expected_user_value=0.7, confidence=0.8, urgency="medium",
        interruption_cost="low", risk="R1", estimated_cost="low",
        observed_at=NOW, expires_at=NOW,
    ).to_dict()

    assert "/var/folders" not in str(payload)
    assert "sk-live-secret" not in str(payload)


def test_live_shadow_scan_wires_goal_graph_and_all_detector_inputs(
    monkeypatch, tmp_path
):
    from agent.raphael.opportunity import read_goal_graph, scan_shadow_opportunities

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    active_mission = {
        "mission_id": "mission-paused",
        "goal": "resume release",
        "phase": "paused",
        "blockers": ["approval"],
        "dependencies": ["mission-parent"],
        "proof_status": "pending",
        "last_evidence": ["focused_tests"],
        "next_action": "prepare release notes",
        "updated_at": NOW.isoformat(),
    }
    evolution_records = (
        {
            "metadata": {
                "failure_cluster_id": "gateway:timeout",
                "resolved_blockers": ["provider credential restored"],
                "runtime_anomalies": ["gateway_pid_changed"],
            }
        },
        {"metadata": {"failure_cluster_id": "gateway:timeout"}},
    )

    opportunities = scan_shadow_opportunities(
        active_mission=active_mission,
        evolution_records=evolution_records,
        now=NOW,
    )

    assert {item.kind for item in opportunities} == {
        "resolved_blocker",
        "recurring_failure",
        "runtime_anomaly",
        "sufficient_evidence",
        "low_risk_preparation",
    }
    graph = read_goal_graph()
    assert len(graph) == 1
    assert graph[0].goal_id == "mission-paused"
    assert graph[0].status == "paused"
    assert graph[0].dependencies == ("mission-parent",)
    assert graph[0].blocker_ids == ("approval",)


def test_live_shadow_scan_detects_blocker_resolution_and_pauses_prior_goal(
    monkeypatch, tmp_path
):
    from agent.raphael.opportunity import read_goal_graph, scan_shadow_opportunities

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    first = {
        "mission_id": "mission-first", "goal": "fix provider", "phase": "blocked",
        "blockers": ["provider credential"], "proof_status": "blocked",
        "last_evidence": [], "next_action": "wait for credential",
        "updated_at": NOW.isoformat(),
    }
    scan_shadow_opportunities(
        active_mission=first, evolution_records=(), now=NOW
    )
    resolved = {**first, "blockers": [], "phase": "active", "proof_status": "pending"}

    opportunities = scan_shadow_opportunities(
        active_mission=resolved, evolution_records=(),
        now=NOW + timedelta(seconds=1),
    )

    assert "resolved_blocker" in {item.kind for item in opportunities}
    second = {
        **resolved, "mission_id": "mission-second", "goal": "ship release",
    }
    scan_shadow_opportunities(
        active_mission=second, evolution_records=(),
        now=NOW + timedelta(seconds=2),
    )
    graph = read_goal_graph()
    assert [node.goal_id for node in graph[:2]] == [
        "mission-second", "mission-first"
    ]
    assert graph[1].status == "paused"

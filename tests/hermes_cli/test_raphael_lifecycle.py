from __future__ import annotations

from argparse import Namespace
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest
import yaml


def _read_config(home: Path) -> dict:
    path = home / "config.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _write_config(home: Path, payload: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )


def test_install_is_idempotent_and_leaves_raphael_disabled(monkeypatch, tmp_path):
    from hermes_cli.raphael_lifecycle import install_raphael

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    _write_config(hermes_home, {"plugins": {"enabled": ["other"]}})

    first = install_raphael()
    second = install_raphael()

    assert first.changed is True
    assert second.changed is False
    config = _read_config(hermes_home)
    assert config["plugins"]["enabled"].count("raphael") == 1
    assert config["plugins"]["enabled"] == ["other", "raphael"]
    assert config["raphael"]["enabled"] is False
    assert config["raphael"]["default_conversation_mode_enabled"] is False
    assert config["raphael"]["mode"] == "advisor"
    assert config["raphael"]["opportunity"] == {
        "mode": "shadow",
        "stale_after_seconds": 86400,
        "cooldown_seconds": 3600,
        "expiry_seconds": 86400,
    }


def test_enable_turns_on_public_raphael_injection_surfaces(monkeypatch, tmp_path):
    from agent.raphael.governor import should_apply_raphael_response_governor
    from agent.raphael.observer import should_inject_raphael_observation
    from agent.raphael.prompt import build_raphael_mode_prompt
    from hermes_cli.config import load_config
    from hermes_cli.raphael_lifecycle import enable_raphael, install_raphael

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))

    install_raphael()
    result = enable_raphael()

    assert result.changed is True
    config = load_config()
    assert config["raphael"]["enabled"] is True
    assert config["raphael"]["default_conversation_mode_enabled"] is True
    assert config["plugins"]["enabled"].count("raphael") == 1
    assert "Raphael Mode" in build_raphael_mode_prompt(config)
    assert should_inject_raphael_observation(config)
    assert should_apply_raphael_response_governor(config)


def test_disable_turns_off_public_raphael_injection_surfaces(monkeypatch, tmp_path):
    from agent.raphael.governor import should_apply_raphael_response_governor
    from agent.raphael.observer import should_inject_raphael_observation
    from agent.raphael.prompt import build_raphael_mode_prompt
    from hermes_cli.config import load_config
    from hermes_cli.raphael_lifecycle import disable_raphael, enable_raphael

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    enable_raphael()

    result = disable_raphael()

    assert result.changed is True
    config = load_config()
    assert config["raphael"]["enabled"] is False
    assert config["raphael"]["default_conversation_mode_enabled"] is False
    assert build_raphael_mode_prompt(config) == ""
    assert not should_inject_raphael_observation(config)
    assert not should_apply_raphael_response_governor(config)


def test_status_reports_lifecycle_without_creating_runtime_state(
    monkeypatch, tmp_path, capsys
):
    from hermes_cli.raphael_lifecycle import raphael_command

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))

    exit_code = raphael_command(Namespace(raphael_action="status"))

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Raphael lifecycle status" in out
    assert "Installed: no" in out
    assert "Enabled: no" in out
    assert "Next action: hermes raphael install" in out
    assert "Gateway process evidence: unavailable" in out
    assert "Run `hermes gateway status` for live process truth." in out
    assert not (hermes_home / "raphael").exists()


def test_status_reports_mission_summary_without_leaking_evidence_refs(
    monkeypatch, tmp_path, capsys
):
    from agent.raphael.models import MissionArtifact, RaphaelMission, RaphaelState
    from agent.raphael.state import write_state
    from hermes_cli.raphael_lifecycle import raphael_command

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    now = datetime(2026, 7, 1, 15, 30, tzinfo=timezone.utc)
    artifact = MissionArtifact(
        artifact_id="image-1",
        kind="image",
        label="Hero image",
        uri="/private/tmp/raphael-secret-selected.png",
        created_at=now,
    )
    mission = RaphaelMission(
        mission_id="mission-1",
        goal="Ship Raphael phase 2",
        active_artifact_id="image-1",
        artifacts=(artifact,),
        success_conditions=("goal state visible",),
        phase="planning",
        blockers=(),
        next_action="run CLI status smoke",
        selected_strategy="issue-scoped TDD",
        required_proofs=("unit tests", "status smoke"),
        last_evidence=(
            "/private/tmp/provider-raw.log",
            "base64:rejected-candidate",
            "candidate:old-image",
        ),
        updated_at=now,
    )

    write_state(
        RaphaelState(
            status_cards=(),
            action_proposals=(),
            active_mission=mission,
            updated_at=now,
        )
    )

    exit_code = raphael_command(Namespace(raphael_action="status"))

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Current mission: mission-1" in out
    assert "Goal: Ship Raphael phase 2" in out
    assert "Phase: planning" in out
    assert "Active artifact: Hero image (image-1)" in out
    assert "Required proofs: 2" in out
    assert "Last evidence: 3 recorded" in out
    assert "Next mission action: run CLI status smoke" in out
    assert "/private/tmp" not in out
    assert "base64" not in out
    assert "candidate:old-image" not in out


def test_uninstall_removes_only_raphael_owned_state(monkeypatch, tmp_path):
    from hermes_cli.raphael_lifecycle import uninstall_raphael

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    _write_config(
        hermes_home,
        {
            "plugins": {
                "enabled": ["other", "raphael"],
                "disabled": ["legacy", "raphael"],
            },
            "raphael": {
                "enabled": True,
                "default_conversation_mode_enabled": True,
                "mode": "advisor",
            },
        },
    )
    (hermes_home / "raphael").mkdir(parents=True)
    (hermes_home / "raphael" / "state.json").write_text("{}", encoding="utf-8")
    (hermes_home / "memories").mkdir()
    (hermes_home / "memories" / "keep.txt").write_text("keep", encoding="utf-8")

    result = uninstall_raphael()

    assert result.changed is True
    config = _read_config(hermes_home)
    assert config["plugins"]["enabled"] == ["other"]
    assert config["plugins"]["disabled"] == ["legacy"]
    assert config["raphael"]["enabled"] is False
    assert config["raphael"]["default_conversation_mode_enabled"] is False
    assert not (hermes_home / "raphael").exists()
    assert (hermes_home / "memories" / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_uninstall_is_noop_when_raphael_was_never_installed(monkeypatch, tmp_path):
    from hermes_cli.raphael_lifecycle import uninstall_raphael

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))

    result = uninstall_raphael()

    assert result.changed is False
    assert not (hermes_home / "config.yaml").exists()
    assert not (hermes_home / "raphael").exists()


def test_raphael_parser_registers_lifecycle_actions():
    from hermes_cli._parser import build_top_level_parser
    from hermes_cli.subcommands.raphael import build_raphael_parser

    parser, subparsers, _chat_parser = build_top_level_parser()

    def _dispatch(args):
        return args

    build_raphael_parser(subparsers, cmd_raphael=_dispatch)

    args = parser.parse_args(["raphael", "enable"])

    assert args.raphael_action == "enable"
    assert args.func(args) is args


def test_raphael_parser_registers_upgrade_transaction_actions():
    from hermes_cli._parser import build_top_level_parser
    from hermes_cli.subcommands.raphael import build_raphael_parser

    parser, subparsers, _chat_parser = build_top_level_parser()

    def _dispatch(args):
        return args

    build_raphael_parser(subparsers, cmd_raphael=_dispatch)

    upgrade = parser.parse_args(["raphael", "upgrade", "--dry-run"])
    rollback = parser.parse_args(["raphael", "rollback"])
    version = parser.parse_args(["raphael", "version"])

    assert upgrade.raphael_action == "upgrade"
    assert upgrade.dry_run is True
    assert upgrade.check is False
    assert rollback.raphael_action == "rollback"
    assert version.raphael_action == "version"


def test_raphael_version_command_reports_public_contract(capsys):
    from hermes_cli.raphael_lifecycle import raphael_command

    exit_code = raphael_command(Namespace(raphael_action="version"))

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Raphael Edition 1.0.0" in out
    assert "Runtime API: 1" in out
    assert "State schema: 2" in out


def test_unknown_raphael_action_usage_lists_edition_commands(capsys):
    from hermes_cli.raphael_lifecycle import raphael_command

    assert raphael_command(Namespace(raphael_action="unknown")) == 2
    output = capsys.readouterr().out
    assert "upgrade" in output
    assert "rollback" in output
    assert "version" in output


def test_raphael_upgrade_check_is_non_mutating(monkeypatch, tmp_path, capsys):
    from hermes_cli.raphael_lifecycle import raphael_command

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))

    exit_code = raphael_command(
        Namespace(
            raphael_action="upgrade",
            check=True,
            dry_run=False,
            manifest="",
            payload="",
        )
    )

    assert exit_code == 0
    assert "Upgrade status: compatible" in capsys.readouterr().out
    assert not (home / "config.yaml").exists()
    assert not (home / "raphael").exists()


def test_raphael_upgrade_check_uses_live_release_identity(monkeypatch, tmp_path, capsys):
    import hermes_cli

    from hermes_cli.raphael_lifecycle import raphael_command

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.setattr(hermes_cli, "__release_date__", "2026.8.0")

    exit_code = raphael_command(
        Namespace(
            raphael_action="upgrade", check=True, dry_run=False,
            manifest="", payload="",
        )
    )

    assert exit_code == 1
    assert "Failure class: incompatible_runtime" in capsys.readouterr().out


def test_raphael_upgrade_dry_run_checks_plan_without_runtime_state(monkeypatch, tmp_path, capsys):
    from hermes_cli.raphael_lifecycle import raphael_command

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))

    exit_code = raphael_command(
        Namespace(
            raphael_action="upgrade", check=False, dry_run=True,
            manifest="", payload="",
        )
    )

    assert exit_code == 0
    assert "Upgrade status: dry_run_ready" in capsys.readouterr().out
    assert not (home / "config.yaml").exists()
    assert not (home / "raphael").exists()


def test_raphael_rollback_restores_latest_snapshot(
    monkeypatch, tmp_path, capsys
):
    from agent.raphael.upgrade import UpgradeManifest
    from hermes_cli.raphael_lifecycle import raphael_command
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))
    _write_config(home, {"model": {"default": "gpt-5.6-sol"}})
    manifest = UpgradeManifest(
        raphael_version="1.0.0",
        runtime_api=1,
        requires_hermes=">=2026.7.7.2,<2026.8",
        state_schema=2,
        payload_sha256="0" * 64,
    )
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="upgrade-1", restart_gateway=lambda: None,
        smoke=lambda _old_pid: None,
    )
    host.run_phase("snapshot", manifest)
    _write_config(home, {"model": {"default": "broken"}})
    monkeypatch.setattr(
        "hermes_cli.raphael_upgrade_host._restart_launchd_gateway", lambda: None
    )
    monkeypatch.setattr(
        "hermes_cli.raphael_upgrade_host._default_runtime_smoke",
        lambda _old_pid: None,
    )

    exit_code = raphael_command(Namespace(raphael_action="rollback"))

    assert exit_code == 0
    assert "Rollback status: passed" in capsys.readouterr().out
    assert _read_config(home)["model"]["default"] == "gpt-5.6-sol"


def test_raphael_upgrade_and_rollback_cli_never_print_raw_exception_text(
    monkeypatch, tmp_path, capsys
):
    from hermes_cli.raphael_lifecycle import raphael_command

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))
    missing_manifest = "/var/folders/private/sk-live-secret/manifest.json"

    exit_code = raphael_command(
        Namespace(
            raphael_action="upgrade", check=False, dry_run=False,
            manifest=missing_manifest, payload="",
        )
    )
    output = capsys.readouterr().out

    assert exit_code == 1
    assert "invalid_release_input" in output
    assert "/var/folders" not in output
    assert "sk-live-secret" not in output

    snapshot = home / "raphael" / "snapshots" / "snapshot-secret"
    snapshot.mkdir(parents=True)
    (snapshot / "snapshot.json").write_text("{}", encoding="utf-8")

    def secret_rollback(_self, _snapshot_id):
        raise RuntimeError("sk-live-secret at /var/folders/private/state")

    monkeypatch.setattr(
        "hermes_cli.raphael_upgrade_host.LocalRaphaelUpgradeHost.rollback",
        secret_rollback,
    )

    exit_code = raphael_command(Namespace(raphael_action="rollback"))
    output = capsys.readouterr().out

    assert exit_code == 1
    assert "Rollback status: failed" in output
    assert "/var/folders" not in output
    assert "sk-live-secret" not in output


def test_raphael_upgrade_persists_privacy_safe_transaction_report(
    monkeypatch, tmp_path, capsys
):
    from hermes_cli.raphael_lifecycle import raphael_command

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))
    _write_config(home, {"model": {"default": "gpt-5.6-sol"}})
    monkeypatch.setattr(
        "hermes_cli.raphael_upgrade_host._restart_launchd_gateway", lambda: None
    )
    monkeypatch.setattr(
        "hermes_cli.raphael_upgrade_host._default_runtime_smoke",
        lambda _old_pid: None,
    )

    exit_code = raphael_command(
        Namespace(
            raphael_action="upgrade",
            check=False,
            dry_run=False,
            manifest="",
            payload="",
        )
    )

    assert exit_code == 0
    assert "Upgrade status: upgraded" in capsys.readouterr().out
    reports = list((home / "raphael" / "release").glob("upgrade-*.json"))
    assert len(reports) == 1
    report = json.loads(reports[0].read_text())
    assert report["status"] == "upgraded"
    assert report["rollback_status"] == "not_required"
    assert _read_config(home)["model"]["default"] == "gpt-5.6-sol"


def test_raphael_parser_registers_proposal_approval_actions():
    from hermes_cli._parser import build_top_level_parser
    from hermes_cli.subcommands.raphael import build_raphael_parser

    parser, subparsers, _chat_parser = build_top_level_parser()

    def _dispatch(args):
        return args

    build_raphael_parser(subparsers, cmd_raphael=_dispatch)

    args = parser.parse_args(["raphael", "proposal", "approve", "proposal-1"])

    assert args.raphael_action == "proposal"
    assert args.proposal_action == "approve"
    assert args.proposal_id == "proposal-1"
    assert args.func(args) is args


def test_raphael_parser_registers_public_readiness_action():
    from hermes_cli._parser import build_top_level_parser
    from hermes_cli.subcommands.raphael import build_raphael_parser

    parser, subparsers, _chat_parser = build_top_level_parser()

    def _dispatch(args):
        return args

    build_raphael_parser(subparsers, cmd_raphael=_dispatch)

    args = parser.parse_args(
        [
            "raphael",
            "readiness",
            "--llm-smoke-session-id",
            "phase6-smoke-session",
            "--llm-smoke-evidence-file",
            "/tmp/raphael-llm-smoke.json",
            "--gate-output",
            "/tmp/raphael-readiness.json",
        ]
    )

    assert args.raphael_action == "readiness"
    assert args.llm_smoke_session_id == "phase6-smoke-session"
    assert args.llm_smoke_evidence_file == "/tmp/raphael-llm-smoke.json"
    assert args.gate_output == "/tmp/raphael-readiness.json"
    assert args.func(args) is args


def test_raphael_parser_registers_media_readiness_action():
    from hermes_cli._parser import build_top_level_parser
    from hermes_cli.subcommands.raphael import build_raphael_parser

    parser, subparsers, _chat_parser = build_top_level_parser()

    def _dispatch(args):
        return args

    build_raphael_parser(subparsers, cmd_raphael=_dispatch)

    args = parser.parse_args(
        [
            "raphael",
            "media-readiness",
            "--openai-image-evidence-file",
            "/tmp/openai-image-evidence.json",
            "--openai-image-session-id",
            "phase7-openai-image-session",
            "--current-selected-artifact-id",
            "openai-image-1",
            "--max-evidence-age-seconds",
            "3600",
            "--gate-output",
            "/tmp/raphael-media-readiness.json",
        ]
    )

    assert args.raphael_action == "media-readiness"
    assert args.openai_image_evidence_file == "/tmp/openai-image-evidence.json"
    assert args.openai_image_session_id == "phase7-openai-image-session"
    assert args.current_selected_artifact_id == "openai-image-1"
    assert args.max_evidence_age_seconds == 3600
    assert args.gate_output == "/tmp/raphael-media-readiness.json"
    assert args.func(args) is args


def test_raphael_parser_registers_release_gate_action():
    from hermes_cli._parser import build_top_level_parser
    from hermes_cli.subcommands.raphael import build_raphael_parser

    parser, subparsers, _chat_parser = build_top_level_parser()

    def _dispatch(args):
        return args

    build_raphael_parser(subparsers, cmd_raphael=_dispatch)

    args = parser.parse_args(
        [
            "raphael",
            "release-gate",
            "--lifecycle-evidence-file",
            "/tmp/lifecycle.json",
            "--llm-readiness-file",
            "/tmp/llm.json",
            "--media-readiness-file",
            "/tmp/media.json",
            "--docs-file",
            "/tmp/docs.md",
            "--gate-output",
            "/tmp/release.json",
        ]
    )

    assert args.raphael_action == "release-gate"
    assert args.lifecycle_evidence_file == "/tmp/lifecycle.json"
    assert args.llm_readiness_file == "/tmp/llm.json"
    assert args.media_readiness_file == "/tmp/media.json"
    assert args.docs_files == ["/tmp/docs.md"]
    assert args.gate_output == "/tmp/release.json"
    assert args.func(args) is args


def test_raphael_readiness_command_reports_llm_only_boundary(tmp_path, capsys):
    from hermes_cli.raphael_lifecycle import raphael_command

    smoke_path = tmp_path / "llm-smoke.json"
    gate_output = tmp_path / "readiness.json"
    smoke_path.write_text(
        json.dumps(
                {
                    "session_id": "phase6-smoke-session",
                    "source": "rtk hermes chat",
                    "command": "rtk hermes chat -Q --max-turns 1 -q <phase6 smoke>",
                    "exit_code": 0,
                    "provider": "openai",
                    "model": "gpt-5.5",
                    "response_text": (
                        "LLM-only smoke passed and media/visual/Grok are not ready."
                    ),
                    "evidence_ref": "live-smoke:phase6",
                    "phase6_checks": {
                        "summon_ux": True,
                        "mission_followup": True,
                        "proof_block": True,
                        "evolution_proposal": True,
                        "llm_only_boundary": True,
                    },
                }
            ),
            encoding="utf-8",
    )

    exit_code = raphael_command(
        Namespace(
            raphael_action="readiness",
            llm_smoke_session_id="phase6-smoke-session",
            llm_smoke_evidence_file=str(smoke_path),
            gate_output=str(gate_output),
        )
    )

    out = capsys.readouterr().out
    payload = json.loads(gate_output.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert "Raphael Public LLM Slice Readiness" in out
    assert "Overall: llm_ready" in out
    assert "LLM slice: ready" in out
    assert "Media slice: not ready" in out
    assert "Visual slice: not ready" in out
    assert "Grok slice: not ready" in out
    assert "live-smoke:phase6 session:phase6-smoke-session" in out
    assert payload["status"] == "llm_ready"
    assert payload["slices"]["media"]["ready"] is False


def test_raphael_release_gate_command_reports_verified_public_boundary(
    tmp_path,
    capsys,
):
    from hermes_cli.raphael_lifecycle import raphael_command

    lifecycle_path = tmp_path / "lifecycle.json"
    llm_path = tmp_path / "llm.json"
    media_path = tmp_path / "media.json"
    docs_path = tmp_path / "docs.md"
    gate_output = tmp_path / "release.json"
    lifecycle_path.write_text(
        json.dumps(
            {
                "schema_version": "raphael.lifecycle_evidence.v1",
                "install": True,
                "enable": True,
                "disable": True,
                "uninstall": True,
                "private_output_clean": True,
                "checks": {
                    "install": {"exit_code": 0, "evidence_ref": "lifecycle:install"},
                    "enable": {"exit_code": 0, "evidence_ref": "lifecycle:enable"},
                    "disable": {"exit_code": 0, "evidence_ref": "lifecycle:disable"},
                    "uninstall": {"exit_code": 0, "evidence_ref": "lifecycle:uninstall"},
                },
            }
        ),
        encoding="utf-8",
    )
    llm_path.write_text(
        json.dumps(
            {
                "schema_version": "raphael.public_readiness.v1",
                "status": "llm_ready",
                "slices": {
                    "llm": {"ready": True, "evidence_refs": ["live-smoke:phase6"]},
                    "media": {"ready": False},
                    "visual": {"ready": False},
                    "grok": {"ready": False},
                },
                    "simulation": {
                        "status": "passed",
                        "producer": "production_replay",
                        "cases": [
                        {"case_id": "summon_tool_task", "passed": True},
                        {"case_id": "mission_followup", "passed": True},
                        {"case_id": "ambiguous_clarification", "passed": True},
                        {"case_id": "proof_block", "passed": True},
                            {
                                "case_id": "production_finalizer_proof_block",
                                "passed": True,
                            },
                        {"case_id": "evolution_proposal", "passed": True},
                        {"case_id": "proposal_lifecycle_status", "passed": True},
                        {"case_id": "public_claim_boundary", "passed": True},
                    ],
                },
                "live_smoke": {
                    "status": "passed",
                    "provider": "openai",
                    "model": "gpt-5.5",
                    "failure_layer": None,
                    "evidence_refs": ["live-smoke:phase6"],
                },
            }
        ),
        encoding="utf-8",
    )
    media_path.write_text(
        json.dumps(
            {
                "schema_version": "raphael.media_readiness.v1",
                "status": "openai_image_ready",
                "openai_image": {
                    "status": "passed",
                    "provider": "openai",
                    "capability": "image",
                    "selected_artifact_id": "openai-image-1",
                    "dimensions": {"width": 1536, "height": 1024},
                    "quality_score": 0.89,
                    "verification_contract": "raphael.media.openai_image.phase7.current_selected.v1",
                    "evidence_refs": [
                        "generation:openai-image-1",
                        "selection:openai-image-1",
                        "freshness:phase7-session",
                        "dedupe:openai-image-1",
                        "geometry:1536x1024",
                        "quality-review:openai-image-1",
                    ],
                },
                "slices": {
                    "openai_image": {
                        "ready": True,
                        "evidence_refs": [
                            "generation:openai-image-1",
                            "selection:openai-image-1",
                            "freshness:phase7-session",
                            "dedupe:openai-image-1",
                            "geometry:1536x1024",
                            "quality-review:openai-image-1",
                        ],
                    },
                    "grok_web_imagine": {"ready": False},
                    "video": {"ready": False},
                    "slack_delivery": {"ready": False},
                    "full_media": {"ready": False},
                },
            }
        ),
        encoding="utf-8",
    )
    docs_path.write_text(
        "Raphael release candidate is ready for LLM and OpenAI image. "
        "Grok Web Imagine, video, Slack delivery, and full media are not ready.",
        encoding="utf-8",
    )

    exit_code = raphael_command(
        Namespace(
            raphael_action="release-gate",
            lifecycle_evidence_file=str(lifecycle_path),
            llm_readiness_file=str(llm_path),
            media_readiness_file=str(media_path),
            docs_files=[str(docs_path)],
            gate_output=str(gate_output),
        )
    )

    out = capsys.readouterr().out
    payload = json.loads(gate_output.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert "Raphael Release Candidate Gate" in out
    assert "Overall: release_candidate_ready" in out
    assert "Grok Web Imagine: blocked" in out
    assert payload["status"] == "release_candidate_ready"
    assert payload["slices"]["full_media"]["ready"] is False


def test_raphael_release_gate_command_exits_nonzero_for_overclaiming_docs(
    tmp_path,
    capsys,
):
    from hermes_cli.raphael_lifecycle import raphael_command

    lifecycle_path = tmp_path / "lifecycle.json"
    llm_path = tmp_path / "llm.json"
    media_path = tmp_path / "media.json"
    docs_path = tmp_path / "docs.md"
    lifecycle_path.write_text(
        json.dumps(
            {
                "install": True,
                "enable": True,
                "disable": True,
                "uninstall": True,
                "private_output_clean": True,
            }
        ),
        encoding="utf-8",
    )
    llm_path.write_text(
        json.dumps({"status": "llm_ready", "slices": {"llm": {"ready": True}}}),
        encoding="utf-8",
    )
    media_path.write_text(
        json.dumps(
            {
                "status": "openai_image_ready",
                "slices": {
                    "openai_image": {"ready": True},
                    "grok_web_imagine": {"ready": False},
                    "video": {"ready": False},
                    "slack_delivery": {"ready": False},
                    "full_media": {"ready": False},
                },
            }
        ),
        encoding="utf-8",
    )
    docs_path.write_text("Grok Web Imagine and video are ready.", encoding="utf-8")

    exit_code = raphael_command(
        Namespace(
            raphael_action="release-gate",
            lifecycle_evidence_file=str(lifecycle_path),
            llm_readiness_file=str(llm_path),
            media_readiness_file=str(media_path),
            docs_files=[str(docs_path)],
            gate_output="",
        )
    )

    out = capsys.readouterr().out

    assert exit_code == 1
    assert "Overall: blocked" in out
    assert "public_claim_boundary_failed" in out


def test_raphael_media_readiness_command_marks_only_openai_image_slice_ready(
    tmp_path,
    capsys,
):
    from hermes_cli.raphael_lifecycle import raphael_command

    evidence_path = tmp_path / "openai-image-evidence.json"
    gate_output = tmp_path / "media-readiness.json"
    evidence_path.write_text(
        json.dumps(
                {
                    "session_id": "phase7-openai-image-session",
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "provider": "openai",
                    "capability": "image",
                    "status": "success",
                "artifact_id": "openai-image-1",
                "selected_artifact_id": "openai-image-1",
                "fresh": True,
                "rejected": False,
                "duplicated": False,
                    "dimensions": {"width": 1536, "height": 1024},
                    "quality": {"passed": True, "score": 0.89},
                    "evidence_refs": {
                        "generation": "generation:openai-image-1",
                        "selection": "selection:openai-image-1",
                        "freshness": "freshness:phase7-openai-image-session",
                        "dedupe": "dedupe:openai-image-1",
                        "geometry": "geometry:1536x1024",
                        "quality_review": "quality-review:openai-image-1",
                    },
                    "artifact_path": "/private/tmp/secret-openai-image.png",
                    "provider_response": "data:image/png;base64,abc123",
                }
        ),
        encoding="utf-8",
    )

    exit_code = raphael_command(
            Namespace(
                raphael_action="media-readiness",
                openai_image_evidence_file=str(evidence_path),
                openai_image_session_id="phase7-openai-image-session",
                current_selected_artifact_id="openai-image-1",
                max_evidence_age_seconds=3600,
                gate_output=str(gate_output),
            )
        )

    out = capsys.readouterr().out
    payload_text = gate_output.read_text(encoding="utf-8")
    payload = json.loads(payload_text)

    assert exit_code == 0
    assert "Raphael Media Slice Readiness" in out
    assert "Overall: openai_image_ready" in out
    assert "OpenAI image slice: ready" in out
    assert "Grok Web Imagine slice: not ready" in out
    assert "Video slice: not ready" in out
    assert "Slack delivery slice: not ready" in out
    assert "Full media: blocked" in out
    assert payload["status"] == "openai_image_ready"
    assert payload["slices"]["openai_image"]["ready"] is True
    assert payload["slices"]["grok_web_imagine"]["ready"] is False
    assert payload["slices"]["video"]["ready"] is False
    assert payload["slices"]["full_media"]["ready"] is False
    assert "/private/tmp" not in out
    assert "/private/tmp" not in payload_text
    assert "base64" not in out
    assert "base64" not in payload_text


def test_raphael_media_readiness_command_exits_nonzero_for_setup_blocker(
    tmp_path,
    capsys,
):
    from hermes_cli.raphael_lifecycle import raphael_command

    evidence_path = tmp_path / "openai-image-evidence.json"
    evidence_path.write_text(
        json.dumps(
            {
                "provider": "openai",
                "capability": "image",
                "status": "failed",
                "error_type": "auth_required",
                "message": "OPENAI_API_KEY missing",
                "evidence_ref": "openai-image-live-smoke:phase7",
            }
        ),
        encoding="utf-8",
    )

    exit_code = raphael_command(
            Namespace(
                raphael_action="media-readiness",
                openai_image_evidence_file=str(evidence_path),
                openai_image_session_id="phase7-openai-image-session",
                current_selected_artifact_id="openai-image-1",
                max_evidence_age_seconds=3600,
                gate_output="",
            )
    )

    out = capsys.readouterr().out

    assert exit_code == 1
    assert "Overall: blocked" in out
    assert "OpenAI image blockers: openai_image_setup_required" in out
    assert "artifact_rejected" not in out


def test_raphael_readiness_rejects_mismatched_smoke_session(tmp_path, capsys):
    from hermes_cli.raphael_lifecycle import raphael_command

    smoke_path = tmp_path / "llm-smoke.json"
    smoke_path.write_text(
        json.dumps(
            {
                "session_id": "fake-session",
                "exit_code": 0,
                "provider": "openai",
                "model": "gpt-5.5",
                "response_text": "fake smoke says ready",
                "evidence_ref": "live-smoke:fake",
            }
        ),
        encoding="utf-8",
    )

    exit_code = raphael_command(
        Namespace(
            raphael_action="readiness",
            llm_smoke_session_id="phase6-smoke-session",
            llm_smoke_evidence_file=str(smoke_path),
            gate_output="",
        )
    )

    out = capsys.readouterr().out

    assert exit_code == 1
    assert "Overall: blocked" in out
    assert "live_llm_smoke_failed" in out
    assert "LLM slice: ready" not in out


def test_main_cmd_raphael_exits_nonzero_for_blocked_readiness(capsys):
    from hermes_cli.main import cmd_raphael

    with pytest.raises(SystemExit) as exc:
        cmd_raphael(
            Namespace(
                raphael_action="readiness",
                llm_smoke_session_id="",
                llm_smoke_evidence_file="",
                gate_output="",
            )
        )

    out = capsys.readouterr().out

    assert exc.value.code == 1
    assert "Overall: blocked" in out


def test_raphael_proposal_approve_records_resolution_without_policy_mutation(
    monkeypatch,
    tmp_path,
    capsys,
):
    from agent.raphael.models import ActionProposal, RaphaelState, RiskLevel
    from agent.raphael.state import read_state, write_state
    from hermes_cli.raphael_lifecycle import raphael_command

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    now = datetime(2026, 7, 2, 12, 0, tzinfo=timezone.utc)
    proposal = ActionProposal(
        proposal_id="proposal-1",
        action_type="skill_patch",
        risk=RiskLevel.R2,
        summary="Patch Raphael proof gate after approval.",
        evidence_refs=("evolution:raphael.proof_gate",),
        created_at=now,
        metadata={
            "affected_capability": "raphael.proof_gate",
            "promotion_gate": "focused tests",
            "rollback_condition": "user says 不對 again",
        },
    )
    write_state(
        RaphaelState(status_cards=(), action_proposals=(proposal,), updated_at=now)
    )

    exit_code = raphael_command(
        Namespace(
            raphael_action="proposal",
            proposal_action="approve",
            proposal_id="proposal-1",
        )
    )

    state = read_state()
    out = capsys.readouterr().out

    assert exit_code == 0
    assert "approved" in out
    assert "durable policy was not changed" in out
    assert state.action_proposals[0].status == "approved"
    assert state.action_proposals[0].metadata["resolution"]["status"] == "approved"
    assert (
        state.action_proposals[0].metadata["resolution"]["durable_policy_mutated"]
        is False
    )


def test_raphael_status_includes_sanitized_pending_proposal(monkeypatch, tmp_path):
    from agent.raphael.models import ActionProposal, RaphaelState, RiskLevel
    from agent.raphael.state import write_state
    from hermes_cli.raphael_lifecycle import render_lifecycle_status

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    now = datetime(2026, 7, 2, 12, 0, tzinfo=timezone.utc)
    proposal = ActionProposal(
        proposal_id="proposal-secret",
        action_type="skill_patch",
        risk=RiskLevel.R2,
        summary=(
            "Patch from /private/tmp/raw.log with "
            "data:image/png;base64,SECRET candidate:old-image"
        ),
        evidence_refs=("evolution:raphael.proof_gate",),
        created_at=now,
        metadata={
            "affected_capability": "raphael.proof_gate",
            "confidence": 0.82,
            "promotion_gate": "focused tests plus LLM smoke",
            "rollback_condition": "user says 不對 again",
            "approval_required": True,
            "rollout_plan": {
                "manual_steps": ["Open a scoped PR for raphael.proof_gate."],
            },
        },
    )
    write_state(
        RaphaelState(status_cards=(), action_proposals=(proposal,), updated_at=now)
    )

    out = render_lifecycle_status()

    assert "Raphael Advisor" in out
    assert "proposal-secret" in out
    assert "[redacted-path]" in out
    assert "[redacted-base64]" in out
    assert "[redacted-candidate]" in out
    assert "/private/tmp" not in out
    assert "candidate:old-image" not in out
    assert "Approve: hermes raphael proposal approve proposal-secret" in out


def test_raphael_proposal_approve_prints_steps_and_reject_does_not(
    monkeypatch,
    tmp_path,
    capsys,
):
    from agent.raphael.models import ActionProposal, RaphaelState, RiskLevel
    from agent.raphael.state import read_state, write_state
    from hermes_cli.raphael_lifecycle import raphael_command

    hermes_home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    now = datetime(2026, 7, 2, 12, 0, tzinfo=timezone.utc)
    approve = ActionProposal(
        proposal_id="proposal-approve",
        action_type="skill_patch",
        risk=RiskLevel.R2,
        summary="Patch Raphael proof gate after approval.",
        evidence_refs=("evolution:raphael.proof_gate",),
        created_at=now,
        metadata={
            "rollout_plan": {
                "manual_steps": [
                    "Open a scoped issue or PR for raphael.proof_gate.",
                    "Run the promotion gate before enabling the change.",
                ],
            },
        },
    )
    reject = ActionProposal(
        proposal_id="proposal-reject",
        action_type="skill_patch",
        risk=RiskLevel.R2,
        summary="Patch Raphael proof gate after approval.",
        evidence_refs=("evolution:raphael.proof_gate",),
        created_at=now,
        metadata={
            "rollout_plan": {
                "manual_steps": ["This step must not print on rejection."],
            },
        },
    )
    write_state(
        RaphaelState(
            status_cards=(),
            action_proposals=(approve, reject),
            updated_at=now,
        )
    )

    approve_exit = raphael_command(
        Namespace(
            raphael_action="proposal",
            proposal_action="approve",
            proposal_id="proposal-approve",
        )
    )
    approve_out = capsys.readouterr().out
    reject_exit = raphael_command(
        Namespace(
            raphael_action="proposal",
            proposal_action="reject",
            proposal_id="proposal-reject",
        )
    )
    reject_out = capsys.readouterr().out
    state = read_state()

    assert approve_exit == 0
    assert reject_exit == 0
    assert "Next rollout steps:" in approve_out
    assert "Open a scoped issue or PR for raphael.proof_gate." in approve_out
    assert "rejected" in reject_out
    assert "No rollout steps will be applied." in reject_out
    assert "This step must not print on rejection." not in reject_out
    assert [proposal.status for proposal in state.action_proposals] == [
        "approved",
        "rejected",
    ]


def test_raphael_is_builtin_subcommand_for_fast_parser_path():
    from hermes_cli.main import _BUILTIN_SUBCOMMANDS

    assert "raphael" in _BUILTIN_SUBCOMMANDS

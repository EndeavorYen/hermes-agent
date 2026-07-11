from __future__ import annotations

import json
from pathlib import Path

import yaml


def _write_config(home: Path, payload: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        yaml.safe_dump(payload, sort_keys=False), encoding="utf-8"
    )


def test_local_upgrade_host_snapshot_and_rollback_restore_config(tmp_path):
    from agent.raphael.upgrade import UpgradeManifest
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    original = {"model": {"default": "gpt-5.6-sol"}, "raphael": {"enabled": False}}
    _write_config(home, original)
    manifest = UpgradeManifest(
        raphael_version="1.0.0",
        runtime_api=1,
        requires_hermes=">=2026.7.7.2,<2026.8",
        state_schema=2,
        payload_sha256="0" * 64,
    )
    restarts = []
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-1", restart_gateway=lambda: restarts.append(True)
    )

    host.run_phase("snapshot", manifest)
    (home / "raphael" / "new-after-snapshot.json").write_text("{}")
    _write_config(home, {"model": {"default": "broken"}})
    host.rollback("snapshot-1")

    assert yaml.safe_load((home / "config.yaml").read_text()) == original
    assert restarts == [True]
    assert not (home / "raphael" / "new-after-snapshot.json").exists()


def test_local_upgrade_activation_preserves_provider_policy(monkeypatch, tmp_path):
    from agent.raphael.upgrade import UpgradeManifest
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))
    _write_config(
        home,
        {
            "model": {"default": "gpt-5.6-sol", "reasoning_effort": "medium"},
            "raphael": {"cron_mutation_enabled": False},
        },
    )
    manifest = UpgradeManifest(
        raphael_version="1.0.0",
        runtime_api=1,
        requires_hermes=">=2026.7.7.2,<2026.8",
        state_schema=2,
        payload_sha256="0" * 64,
    )
    restarts = []
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-1", restart_gateway=lambda: restarts.append(True)
    )

    host.run_phase("activate", manifest)
    config = yaml.safe_load((home / "config.yaml").read_text())

    assert config["model"] == {
        "default": "gpt-5.6-sol",
        "reasoning_effort": "medium",
    }
    assert config["raphael"]["enabled"] is True
    assert config["raphael"]["cron_mutation_enabled"] is False
    assert restarts == [True]


def test_local_upgrade_commit_writes_version_marker(tmp_path):
    from agent.raphael.upgrade import UpgradeManifest
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    manifest = UpgradeManifest(
        raphael_version="1.0.0",
        runtime_api=1,
        requires_hermes=">=2026.7.7.2,<2026.8",
        state_schema=2,
        payload_sha256="0" * 64,
    )
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-1", restart_gateway=lambda: None
    )

    host.run_phase("commit", manifest)
    marker = json.loads(
        (home / "raphael" / "edition-version.json").read_text(encoding="utf-8")
    )

    assert marker["raphael_version"] == "1.0.0"
    assert marker["runtime_api"] == 1
    assert marker["state_schema"] == 2

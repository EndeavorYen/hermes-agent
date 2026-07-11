from __future__ import annotations

import json
import hashlib
from pathlib import Path

import yaml


def _write_config(home: Path, payload: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        yaml.safe_dump(payload, sort_keys=False), encoding="utf-8"
    )


def _activation_payload() -> bytes:
    return json.dumps(
        {
            "kind": "bundled_raphael_activation",
            "raphael_version": "1.0.0",
            "runtime_api": 1,
            "state_schema": 2,
        },
        sort_keys=True,
    ).encode()


def _manifest():
    from agent.raphael.upgrade import UpgradeManifest

    return UpgradeManifest(
        raphael_version="1.0.0", runtime_api=1,
        requires_hermes=">=2026.7.7.2,<2026.8", state_schema=2,
        payload_sha256=hashlib.sha256(_activation_payload()).hexdigest(),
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
        home, snapshot_id="snapshot-1", restart_gateway=lambda: restarts.append(True),
        smoke=lambda _old_pid: None,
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
        home, snapshot_id="snapshot-1", restart_gateway=lambda: restarts.append(True),
        smoke=lambda _old_pid: None,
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
        home, snapshot_id="snapshot-1", restart_gateway=lambda: None,
        smoke=lambda _old_pid: None,
    )

    host.run_phase("commit", manifest)
    marker = json.loads(
        (home / "raphael" / "edition-version.json").read_text(encoding="utf-8")
    )

    assert marker["raphael_version"] == "1.0.0"
    assert marker["runtime_api"] == 1
    assert marker["state_schema"] == 2


def test_local_upgrade_host_stages_activation_plan_migrates_and_smokes(monkeypatch, tmp_path):
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))
    _write_config(home, {"model": {"default": "gpt-5.6-sol"}})
    smoke_calls = []
    host = LocalRaphaelUpgradeHost(
        home,
        snapshot_id="snapshot-plan",
        payload=_activation_payload(),
        restart_gateway=lambda: None,
        smoke=lambda _old_pid: smoke_calls.append(True),
    )
    manifest = _manifest()

    for phase in ("resolve", "stage", "snapshot", "migrate", "activate", "verify", "commit"):
        assert host.run_phase(phase, manifest)["status"] == "passed"

    schema_marker = json.loads(
        (home / "raphael" / "state-schema.json").read_text(encoding="utf-8")
    )
    assert schema_marker["state_schema"] == 2
    assert smoke_calls == [True]


def test_local_upgrade_host_rejects_invalid_activation_plan_before_snapshot(tmp_path):
    import pytest

    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    host = LocalRaphaelUpgradeHost(
        tmp_path / "hermes", snapshot_id="snapshot-invalid",
        payload=b'{"kind":"arbitrary_code"}', restart_gateway=lambda: None,
        smoke=lambda _old_pid: None,
    )

    with pytest.raises(RuntimeError, match="activation plan"):
        host.run_phase("resolve", _manifest())
    assert not host.snapshot_dir.exists()


def test_gateway_smoke_requires_new_post_restart_pid(monkeypatch):
    import pytest

    import hermes_cli.raphael_upgrade_host as upgrade_host

    monkeypatch.setattr(upgrade_host.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(upgrade_host.time, "monotonic", _monotonic_counter())
    monkeypatch.setattr(upgrade_host, "_gateway_pid", lambda: 100)

    with pytest.raises(RuntimeError, match="new gateway process"):
        upgrade_host._default_runtime_smoke(100)


def test_gateway_smoke_accepts_changed_post_restart_pid(monkeypatch):
    import hermes_cli.raphael_upgrade_host as upgrade_host

    pids = iter((100, 100, 200))
    monkeypatch.setattr(upgrade_host.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(upgrade_host.time, "monotonic", _monotonic_counter())
    monkeypatch.setattr(upgrade_host, "_gateway_pid", lambda: next(pids, 200))

    upgrade_host._default_runtime_smoke(100)


def test_snapshot_failure_aborts_staged_activation_plan(monkeypatch, tmp_path):
    from agent.raphael.upgrade import run_upgrade_transaction
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(home))

    class SnapshotFailingHost(LocalRaphaelUpgradeHost):
        def run_phase(self, phase, manifest):
            if phase == "snapshot":
                raise RuntimeError("snapshot failed")
            return super().run_phase(phase, manifest)

    host = SnapshotFailingHost(
        home, snapshot_id="snapshot-fail", payload=_activation_payload(),
        restart_gateway=lambda: None, smoke=lambda _old_pid: None,
    )
    report = run_upgrade_transaction(
        _manifest(), payload=_activation_payload(), host=host,
        hermes_version="2026.7.7.2", snapshot_id="snapshot-fail",
    )

    assert report.status == "blocked"
    assert host._staging_dir is None


def _monotonic_counter():
    values = iter(range(100))
    return lambda: float(next(values, 99))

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


def test_rollback_restore_copy_failure_preserves_live_state_and_cleans_staging(
    monkeypatch, tmp_path
):
    import pytest

    import hermes_cli.raphael_upgrade_host as upgrade_host
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    state_dir = home / "raphael" / "durable"
    state_dir.mkdir(parents=True)
    (state_dir / "original.json").write_text("{}", encoding="utf-8")
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-atomic", payload=_activation_payload(),
        restart_gateway=lambda: None, smoke=lambda _old_pid: None,
    )
    host.run_phase("stage", _manifest())
    host.run_phase("snapshot", _manifest())
    (home / "raphael" / "live-after-snapshot.json").write_text(
        "{}", encoding="utf-8"
    )
    real_copytree = upgrade_host.shutil.copytree

    def fail_snapshot_restore(source, destination, *args, **kwargs):
        if "snapshot-atomic/state" in str(source):
            raise OSError("restore copy failed")
        return real_copytree(source, destination, *args, **kwargs)

    monkeypatch.setattr(upgrade_host.shutil, "copytree", fail_snapshot_restore)

    with pytest.raises(OSError, match="restore copy failed"):
        host.rollback("snapshot-atomic")

    assert (home / "raphael" / "live-after-snapshot.json").is_file()
    assert host._staging_dir is None


def test_snapshot_copy_failure_removes_partial_snapshot_and_staging(
    monkeypatch, tmp_path
):
    from agent.raphael.upgrade import run_upgrade_transaction
    import hermes_cli.raphael_upgrade_host as upgrade_host
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    durable = home / "raphael" / "durable"
    durable.mkdir(parents=True)
    (durable / "state.json").write_text("{}", encoding="utf-8")
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-partial", payload=_activation_payload(),
        restart_gateway=lambda: None, smoke=lambda _old_pid: None,
    )
    monkeypatch.setattr(
        upgrade_host.shutil, "copytree",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("snapshot copy")),
    )

    report = run_upgrade_transaction(
        _manifest(), payload=_activation_payload(), host=host,
        hermes_version="2026.7.7.2", snapshot_id="snapshot-partial",
    )

    assert report.status == "blocked"
    assert not host.snapshot_dir.exists()
    assert host._staging_dir is None


def test_config_restore_copy_failure_preserves_live_config(monkeypatch, tmp_path):
    import pytest

    import hermes_cli.raphael_upgrade_host as upgrade_host
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    _write_config(home, {"model": {"default": "before"}})
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-config", payload=_activation_payload(),
        restart_gateway=lambda: None, smoke=lambda _old_pid: None,
    )
    host.run_phase("snapshot", _manifest())
    _write_config(home, {"model": {"default": "current"}})
    real_copy2 = upgrade_host.shutil.copy2

    def partial_copy_then_fail(source, destination, *args, **kwargs):
        if Path(source).name == "config.yaml":
            Path(destination).write_text("partial: true\n", encoding="utf-8")
            raise OSError("config restore copy")
        return real_copy2(source, destination, *args, **kwargs)

    monkeypatch.setattr(upgrade_host.shutil, "copy2", partial_copy_then_fail)

    with pytest.raises(OSError, match="config restore copy"):
        host.rollback("snapshot-config")

    assert yaml.safe_load((home / "config.yaml").read_text()) == {
        "model": {"default": "current"}
    }


def test_state_swap_failure_restores_pre_rollback_live_directory(
    monkeypatch, tmp_path
):
    import pytest

    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    _write_config(home, {"model": {"default": "snapshot-provider"}})
    durable = home / "raphael" / "durable"
    durable.mkdir(parents=True)
    (durable / "original.json").write_text("{}", encoding="utf-8")
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-swap", payload=_activation_payload(),
        restart_gateway=lambda: None, smoke=lambda _old_pid: None,
    )
    host.run_phase("stage", _manifest())
    host.run_phase("snapshot", _manifest())
    _write_config(home, {"model": {"default": "live-provider"}})
    live_marker = home / "raphael" / "live-after-snapshot.json"
    live_marker.write_text("{}", encoding="utf-8")
    real_replace = Path.replace

    def fail_replacement_install(path, target):
        if path.name.startswith(".raphael-restore-") and Path(target).name == "raphael":
            raise OSError("state swap failed")
        return real_replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_replacement_install)

    with pytest.raises(OSError, match="state swap failed"):
        host.rollback("snapshot-swap")

    assert live_marker.is_file()
    assert host.snapshot_dir.is_dir()
    assert yaml.safe_load((home / "config.yaml").read_text()) == {
        "model": {"default": "live-provider"}
    }
    assert host._staging_dir is None


def test_post_restore_gateway_failure_is_reported_as_restored_unverified(tmp_path):
    from hermes_cli.raphael_upgrade_host import LocalRaphaelUpgradeHost

    home = tmp_path / "hermes"
    _write_config(home, {"model": {"default": "before"}})
    host = LocalRaphaelUpgradeHost(
        home, snapshot_id="snapshot-unverified", payload=_activation_payload(),
        restart_gateway=lambda: (_ for _ in ()).throw(RuntimeError("restart")),
        smoke=lambda _old_pid: None,
    )
    host.run_phase("snapshot", _manifest())
    _write_config(home, {"model": {"default": "after"}})

    result = host.rollback("snapshot-unverified")

    assert result == {
        "status": "restored_unverified",
        "snapshot_id": "snapshot-unverified",
        "failure_class": "RuntimeError",
    }
    assert yaml.safe_load((home / "config.yaml").read_text()) == {
        "model": {"default": "before"}
    }


def _monotonic_counter():
    values = iter(range(100))
    return lambda: float(next(values, 99))

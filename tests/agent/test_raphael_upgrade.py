from __future__ import annotations

import hashlib


class FakeHost:
    def __init__(self, *, fail_phase: str = "", soft_fail_phase: str = "", rollback_fails: bool = False):
        self.fail_phase = fail_phase
        self.soft_fail_phase = soft_fail_phase
        self.rollback_fails = rollback_fails
        self.calls: list[str] = []

    def run_phase(self, phase, manifest):
        self.calls.append(phase)
        if phase == self.fail_phase:
            raise RuntimeError(f"{phase} exploded")
        if phase == self.soft_fail_phase:
            return {"phase": phase, "status": "failed"}
        return {"phase": phase, "status": "passed"}

    def check_phase(self, phase, manifest):
        self.calls.append(f"check:{phase}")
        if phase == self.fail_phase:
            raise RuntimeError(f"{phase} exploded")
        return {"phase": phase, "status": "passed"}

    def rollback(self, snapshot_id):
        self.calls.append(f"rollback:{snapshot_id}")
        if self.rollback_fails:
            raise RuntimeError("rollback exploded")
        return {"status": "passed"}

    def abort(self):
        self.calls.append("abort")


def _manifest(payload: bytes = b"raphael-edition"):
    from agent.raphael.upgrade import UpgradeManifest

    return UpgradeManifest.from_mapping(
        {
            "raphael_version": "1.0.0",
            "runtime_api": 1,
            "requires_hermes": ">=2026.7.7.2,<2026.8",
            "state_schema": 2,
            "payload_sha256": hashlib.sha256(payload).hexdigest(),
        }
    )


def test_upgrade_transaction_runs_every_phase_and_commits():
    from agent.raphael.upgrade import UPGRADE_PHASES, run_upgrade_transaction

    host = FakeHost()
    report = run_upgrade_transaction(
        _manifest(),
        payload=b"raphael-edition",
        host=host,
        hermes_version="2026.7.7.2",
        snapshot_id="snapshot-1",
    )

    assert report.status == "upgraded"
    assert report.rollback_status == "not_required"
    assert host.calls == list(UPGRADE_PHASES)
    assert [item["status"] for item in report.phases] == ["passed"] * len(
        UPGRADE_PHASES
    )


def test_dry_run_validates_without_host_mutation():
    from agent.raphael.upgrade import UPGRADE_PHASES, run_upgrade_transaction

    host = FakeHost()
    report = run_upgrade_transaction(
        _manifest(),
        payload=b"raphael-edition",
        host=host,
        hermes_version="2026.7.7.2",
        snapshot_id="snapshot-1",
        dry_run=True,
    )

    assert report.status == "dry_run_ready"
    assert host.calls == [f"check:{phase}" for phase in UPGRADE_PHASES]


def test_check_only_validates_without_host_mutation():
    from agent.raphael.upgrade import run_upgrade_transaction

    host = FakeHost()
    report = run_upgrade_transaction(
        _manifest(),
        payload=b"raphael-edition",
        host=host,
        hermes_version="2026.7.7.2",
        snapshot_id="snapshot-1",
        check_only=True,
    )

    assert report.status == "compatible"
    assert host.calls == ["check:preflight"]


def test_check_only_fails_closed_when_platform_preflight_fails():
    from agent.raphael.upgrade import run_upgrade_transaction

    report = run_upgrade_transaction(
        _manifest(), payload=b"raphael-edition",
        host=FakeHost(fail_phase="preflight"),
        hermes_version="2026.7.7.2", snapshot_id="snapshot-check",
        check_only=True,
    )

    assert report.status == "blocked"
    assert report.failure_class == "check_preflight_failed"


def test_upgrade_rejects_digest_mismatch_before_host_mutation():
    from agent.raphael.upgrade import run_upgrade_transaction

    host = FakeHost()
    report = run_upgrade_transaction(
        _manifest(),
        payload=b"tampered",
        host=host,
        hermes_version="2026.7.7.2",
        snapshot_id="snapshot-1",
    )

    assert report.status == "blocked"
    assert report.failure_class == "payload_digest_mismatch"
    assert host.calls == []


def test_phase_failure_rolls_back_snapshot():
    from agent.raphael.upgrade import run_upgrade_transaction

    host = FakeHost(fail_phase="activate")
    report = run_upgrade_transaction(
        _manifest(),
        payload=b"raphael-edition",
        host=host,
        hermes_version="2026.7.7.2",
        snapshot_id="snapshot-1",
    )

    assert report.status == "rolled_back"
    assert report.failure_class == "activate_failed"
    assert report.rollback_status == "passed"
    assert host.calls[-1] == "rollback:snapshot-1"
    assert "verify" not in host.calls


def test_soft_failed_phase_is_not_reported_as_upgraded():
    from agent.raphael.upgrade import run_upgrade_transaction

    host = FakeHost(soft_fail_phase="activate")
    report = run_upgrade_transaction(
        _manifest(), payload=b"raphael-edition", host=host,
        hermes_version="2026.7.7.2", snapshot_id="snapshot-1",
    )

    assert report.status == "rolled_back"
    assert report.failure_class == "activate_failed"
    assert report.rollback_status == "passed"


def test_pre_snapshot_failure_does_not_attempt_rollback():
    from agent.raphael.upgrade import run_upgrade_transaction

    host = FakeHost(fail_phase="preflight")
    report = run_upgrade_transaction(
        _manifest(), payload=b"raphael-edition", host=host,
        hermes_version="2026.7.7.2", snapshot_id="snapshot-1",
    )

    assert report.status == "blocked"
    assert report.failure_class == "preflight_failed"
    assert report.rollback_status == "not_available"
    assert not any(call.startswith("rollback:") for call in host.calls)
    assert host.calls[-1] == "abort"


def test_rollback_failure_report_does_not_persist_secret_exception_text():
    from agent.raphael.upgrade import run_upgrade_transaction

    class SecretFailingRollbackHost(FakeHost):
        def rollback(self, snapshot_id):
            raise RuntimeError(
                "token sk-live-secret at /var/folders/private/runtime.json"
            )

    report = run_upgrade_transaction(
        _manifest(), payload=b"raphael-edition",
        host=SecretFailingRollbackHost(fail_phase="activate"),
        hermes_version="2026.7.7.2", snapshot_id="snapshot-privacy",
    ).to_dict()

    assert report["status"] == "rollback_failed"
    assert "sk-live-secret" not in str(report)
    assert "/var/folders" not in str(report)


def test_restored_but_unverified_rollback_is_not_reported_as_manual_recovery():
    from agent.raphael.upgrade import run_upgrade_transaction

    class RestoredUnverifiedHost(FakeHost):
        def rollback(self, snapshot_id):
            return {"status": "restored_unverified", "failure_class": "RuntimeError"}

    report = run_upgrade_transaction(
        _manifest(), payload=b"raphael-edition",
        host=RestoredUnverifiedHost(fail_phase="activate"),
        hermes_version="2026.7.7.2", snapshot_id="snapshot-unverified",
    )

    assert report.status == "rollback_unverified"
    assert report.rollback_status == "restored_unverified"
    assert report.next_action == "Snapshot restored; restart and verify the gateway."


def test_manifest_runtime_api_and_state_schema_are_checked_against_live_runtime():
    from agent.raphael.upgrade import UpgradeManifest, run_upgrade_transaction

    host = FakeHost()
    bad = UpgradeManifest(
        raphael_version="1.0.0", runtime_api=99,
        requires_hermes=">=2026.7.7.2,<2026.8", state_schema=99,
        payload_sha256=hashlib.sha256(b"raphael-edition").hexdigest(),
    )
    report = run_upgrade_transaction(
        bad, payload=b"raphael-edition", host=host,
        hermes_version="2026.7.7.2", snapshot_id="snapshot-1",
    )

    assert report.status == "blocked"
    assert report.failure_class == "incompatible_runtime"
    assert host.calls == []


def test_rollback_failure_is_not_reported_as_recovered():
    from agent.raphael.upgrade import run_upgrade_transaction

    host = FakeHost(fail_phase="migrate", rollback_fails=True)
    report = run_upgrade_transaction(
        _manifest(),
        payload=b"raphael-edition",
        host=host,
        hermes_version="2026.7.7.2",
        snapshot_id="snapshot-1",
    )

    assert report.status == "rollback_failed"
    assert report.failure_class == "migrate_failed"
    assert report.rollback_status == "failed"
    assert report.next_action == "Manual recovery required: RuntimeError."


def test_manifest_rejects_non_finite_or_wrong_typed_versions():
    import pytest

    from agent.raphael.upgrade import UpgradeManifestError, UpgradeManifest

    with pytest.raises(UpgradeManifestError, match="runtime_api"):
        UpgradeManifest.from_mapping(
            {
                "raphael_version": "1.0.0",
                "runtime_api": True,
                "requires_hermes": ">=2026.7.7.2,<2026.8",
                "state_schema": 2,
                "payload_sha256": "0" * 64,
            }
        )

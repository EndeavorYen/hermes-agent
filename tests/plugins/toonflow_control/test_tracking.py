from __future__ import annotations

from plugins.toonflow_control.tracking import (
    DeliveryState,
    RunTrackerStore,
    TrackingRecord,
    TrackingState,
)


def record(
    run_id: str,
    *,
    state: TrackingState = TrackingState.ACCEPTED,
) -> TrackingRecord:
    return TrackingRecord.new(
        run_id=run_id,
        project_id=42,
        session_id="session-1",
        platform="slack",
        chat_id="C123",
        thread_id="171.22",
        state=state,
        now=10.0,
    )


def test_store_recovers_active_run_after_reopen(tmp_path):
    path = tmp_path / "tracking.sqlite3"
    first = RunTrackerStore(path)
    first.enroll(record("run-1"))
    first.close()

    reopened = RunTrackerStore(path)
    recovered = reopened.list_active()

    assert [item.run_id for item in recovered] == ["run-1"]
    assert recovered[0].platform == "slack"
    assert recovered[0].chat_id == "C123"
    assert recovered[0].thread_id == "171.22"


def test_reconcile_persists_selected_film_and_stage(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1"))

    updated = store.reconcile(
        "run-1",
        state=TrackingState.COMPLETED,
        last_stage="completed",
        provider_updated_at=25.0,
        selected_sha256="a" * 64,
        selected_path="/private/tmp/selected-film.mp4",
        now=30.0,
    )

    assert updated.state is TrackingState.COMPLETED
    assert updated.last_stage == "completed"
    assert updated.provider_updated_at == 25.0
    assert updated.selected_sha256 == "a" * 64
    assert updated.selected_path == "/private/tmp/selected-film.mp4"
    assert updated.delivery_state is DeliveryState.PENDING


def test_delivery_reservation_is_idempotent_for_selected_checksum(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1"))
    store.reconcile(
        "run-1",
        state=TrackingState.COMPLETED,
        last_stage="completed",
        provider_updated_at=25.0,
        selected_sha256="a" * 64,
        selected_path="/private/tmp/selected-film.mp4",
        now=30.0,
    )

    assert store.reserve_delivery("run-1", "a" * 64, now=31.0) is True
    assert store.reserve_delivery("run-1", "a" * 64, now=32.0) is False
    assert store.reserve_delivery("run-1", "a" * 64, now=632.0) is False

    delivered = store.confirm_delivery(
        "run-1",
        selected_sha256="a" * 64,
        receipt_id="receipt-1",
        now=33.0,
    )
    assert delivered.delivery_state is DeliveryState.DELIVERED
    assert delivered.delivery_receipt == "receipt-1"


def test_failed_delivery_can_be_retried_without_duplicate_confirmation(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1"))
    store.reconcile(
        "run-1",
        state=TrackingState.COMPLETED,
        last_stage="completed",
        provider_updated_at=25.0,
        selected_sha256="b" * 64,
        selected_path="/private/tmp/selected-film.mp4",
        now=30.0,
    )
    assert store.reserve_delivery("run-1", "b" * 64, now=31.0)

    failed = store.fail_delivery(
        "run-1",
        selected_sha256="b" * 64,
        now=32.0,
    )
    assert failed.delivery_state is DeliveryState.FAILED
    assert store.reserve_delivery("run-1", "b" * 64, now=33.0)


def test_terminal_runs_leave_active_recovery_only_after_delivery_or_failure(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1"))
    store.enroll(record("run-2"))
    store.reconcile(
        "run-1",
        state=TrackingState.DELIVERED,
        last_stage="delivered",
        provider_updated_at=20.0,
        now=21.0,
    )
    store.reconcile(
        "run-2",
        state=TrackingState.FAILED,
        last_stage="failed",
        provider_updated_at=20.0,
        now=21.0,
    )

    assert store.list_active() == []

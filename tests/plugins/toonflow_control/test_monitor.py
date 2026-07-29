from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest

from plugins.toonflow_control.gateway_delivery import GatewayDeliveryRegistry
from plugins.toonflow_control.monitor import ToonflowRunMonitor
from plugins.toonflow_control.tracking import (
    DeliveryState,
    RunTrackerStore,
    TrackingRecord,
    TrackingState,
)


class ScriptedClient:
    def __init__(self, runs: Iterable[dict[str, Any]]) -> None:
        self.runs = list(runs)
        self.calls: list[str] = []

    def get_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(run_id)
        if len(self.runs) > 1:
            return self.runs.pop(0)
        return self.runs[0]


class RecordingDelivery:
    def __init__(self) -> None:
        self.updates: list[tuple[str, str]] = []
        self.videos: list[tuple[str, str, str]] = []

    async def send_update(
        self,
        record: TrackingRecord,
        message: str,
    ) -> str:
        self.updates.append((record.run_id, message))
        return f"update-{len(self.updates)}"

    async def send_video(
        self,
        record: TrackingRecord,
        *,
        path: str,
        caption: str,
    ) -> str:
        self.videos.append((record.run_id, path, caption))
        return "receipt-1"


def tracked_record(
    run_id: str,
    *,
    now: float = 10.0,
) -> TrackingRecord:
    return TrackingRecord.new(
        run_id=run_id,
        project_id=42,
        session_id="session-1",
        platform="slack",
        chat_id="C123",
        thread_id="171.22",
        now=now,
    )


def processing_run(*, updated_at: float) -> dict[str, Any]:
    return {
        "run_id": "run-1",
        "project_id": 42,
        "state": "processing",
        "updated_at": updated_at,
        "artifacts": [],
    }


@pytest.mark.asyncio
async def test_monitor_recovers_completed_run_and_delivers_once(tmp_path):
    film = tmp_path / "selected-film.mp4"
    film.write_bytes(b"current selected film")
    digest = hashlib.sha256(film.read_bytes()).hexdigest()
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(tracked_record("run-1"))
    client = ScriptedClient(
        [
            {
                "run_id": "run-1",
                "project_id": 42,
                "state": "succeeded",
                "updated_at": 30,
                "artifacts": [],
                "film": {
                    "output_path": str(film),
                    "sha256": digest,
                    "duration_seconds": 30,
                },
            }
        ]
    )
    delivery = RecordingDelivery()
    monitor = ToonflowRunMonitor(
        store,
        client,
        delivery,
        clock=lambda: 40.0,
    )

    await monitor.reconcile_once()
    await monitor.reconcile_once()

    assert len(delivery.videos) == 1
    assert delivery.videos[0][0] == "run-1"
    assert delivery.videos[0][1] == str(film)
    assert store.get("run-1").delivery_state is DeliveryState.DELIVERED
    assert client.calls == ["run-1"]


@pytest.mark.asyncio
async def test_monitor_marks_silent_run_delayed_without_calling_it_failed(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(tracked_record("run-1", now=1.0))
    delivery = RecordingDelivery()
    monitor = ToonflowRunMonitor(
        store,
        ScriptedClient([processing_run(updated_at=1.0)]),
        delivery,
        clock=lambda: 601.0,
        delayed_after_seconds=300.0,
        heartbeat_seconds=300.0,
    )

    await monitor.reconcile_once()

    current = store.get("run-1")
    assert current.state is TrackingState.DELAYED
    assert "still tracked" in delivery.updates[0][1].lower()
    assert "failed" not in delivery.updates[0][1].lower()


@pytest.mark.asyncio
async def test_monitor_returns_delayed_run_to_running_on_new_provider_activity(
    tmp_path,
):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(tracked_record("run-1", now=1.0))
    store.reconcile(
        "run-1",
        state=TrackingState.DELAYED,
        last_stage="delayed",
        provider_updated_at=1.0,
        now=500.0,
        last_user_update_at=500.0,
    )
    delivery = RecordingDelivery()
    monitor = ToonflowRunMonitor(
        store,
        ScriptedClient([processing_run(updated_at=590.0)]),
        delivery,
        clock=lambda: 600.0,
    )

    await monitor.reconcile_once()

    assert store.get("run-1").state is TrackingState.RUNNING
    assert "resumed" in delivery.updates[0][1].lower()


@pytest.mark.asyncio
async def test_monitor_rejects_mismatched_or_missing_selected_film(tmp_path):
    missing = tmp_path / "missing.mp4"
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(tracked_record("run-1"))
    delivery = RecordingDelivery()
    monitor = ToonflowRunMonitor(
        store,
        ScriptedClient(
            [
                {
                    "run_id": "run-1",
                    "project_id": 42,
                    "state": "succeeded",
                    "updated_at": 30,
                    "artifacts": [],
                    "film": {
                        "output_path": str(missing),
                        "sha256": "a" * 64,
                        "duration_seconds": 30,
                    },
                }
            ]
        ),
        delivery,
        clock=lambda: 40.0,
    )

    await monitor.reconcile_once()
    await monitor.reconcile_once()

    assert delivery.videos == []
    assert store.get("run-1").delivery_state is DeliveryState.FAILED
    assert len(delivery.updates) == 2
    assert "artifact validation" in delivery.updates[-1][1].lower()


@pytest.mark.asyncio
async def test_monitor_holds_uncertain_upload_instead_of_risking_duplicate(
    tmp_path,
):
    film = tmp_path / "selected-film.mp4"
    film.write_bytes(b"possibly already delivered")
    digest = hashlib.sha256(film.read_bytes()).hexdigest()
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(tracked_record("run-1"))
    store.reconcile(
        "run-1",
        state=TrackingState.COMPLETED,
        last_stage="completed",
        provider_updated_at=25.0,
        selected_sha256=digest,
        selected_path=str(film),
        now=30.0,
    )
    assert store.reserve_delivery("run-1", digest, now=31.0)
    delivery = RecordingDelivery()
    monitor = ToonflowRunMonitor(
        store,
        ScriptedClient(
            [
                {
                    "run_id": "run-1",
                    "project_id": 42,
                    "state": "succeeded",
                    "updated_at": 30,
                    "artifacts": [],
                    "film": {
                        "output_path": str(film),
                        "sha256": digest,
                    },
                }
            ]
        ),
        delivery,
        clock=lambda: 700.0,
    )

    await monitor.reconcile_once()

    assert delivery.videos == []
    assert "duplicate" in delivery.updates[-1][1].lower()
    assert store.get("run-1").delivery_state is DeliveryState.IN_PROGRESS


class FakePlatform:
    value = "slack"


class FakeSource:
    platform = FakePlatform()
    chat_id = "C123"
    thread_id = "171.22"


class FakeEvent:
    text = "請用 ToonFlow 做一支 30 秒短片"
    source = FakeSource()


class FakeAdapter:
    async def send(self, *_args, **_kwargs):
        raise AssertionError("not used")

    async def send_video(self, *_args, **_kwargs):
        raise AssertionError("not used")


class FakeGateway:
    def __init__(self) -> None:
        self.adapter = FakeAdapter()

    def _adapter_for_source(self, _source):
        return self.adapter


def test_gateway_registry_binds_captured_origin_to_later_session():
    registry = GatewayDeliveryRegistry()

    registry.capture(FakeEvent(), FakeGateway())
    bound = registry.bind_session(
        user_message=FakeEvent.text,
        session_id="session-1",
    )

    assert bound is not None
    assert bound.platform == "slack"
    assert bound.chat_id == "C123"
    assert bound.thread_id == "171.22"
    assert registry.origin_for("session-1") == bound


@pytest.mark.asyncio
async def test_gateway_registry_recovers_delivery_route_after_session_restart():
    class RecordingAdapter:
        def __init__(self) -> None:
            self.videos: list[dict[str, Any]] = []

        async def send_video(self, **kwargs):
            self.videos.append(kwargs)
            return {"success": True, "raw_response": {"file": {"id": "F1"}}}

    gateway = FakeGateway()
    gateway.adapter = RecordingAdapter()
    registry = GatewayDeliveryRegistry()
    registry.register_gateway(FakeEvent(), gateway)
    record = tracked_record("run-1")

    receipt = await registry.send_video(
        record,
        path="/private/tmp/selected.mp4",
        caption="selected",
    )

    assert receipt.startswith("video-")
    assert gateway.adapter.videos == [
        {
            "chat_id": "C123",
            "video_path": "/private/tmp/selected.mp4",
            "caption": "selected",
            "metadata": {"thread_id": "171.22"},
        }
    ]

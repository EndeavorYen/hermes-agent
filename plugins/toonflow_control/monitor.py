"""Independent reconciliation loop for long-running Toonflow control runs."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from .tracking import (
    DeliveryState,
    RunTrackerStore,
    TrackingRecord,
    TrackingState,
)

logger = logging.getLogger(__name__)
_DELIVERY_UNCERTAIN_AFTER_SECONDS = 300.0


class StatusClient(Protocol):
    def get_run(self, run_id: str) -> dict[str, Any]: ...


class DeliverySink(Protocol):
    async def send_update(
        self,
        record: TrackingRecord,
        message: str,
    ) -> str: ...

    async def send_video(
        self,
        record: TrackingRecord,
        *,
        path: str,
        caption: str,
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class RunObservation:
    state: TrackingState
    stage: str
    provider_updated_at: float
    selected_path: str | None
    selected_sha256: str | None
    update_message: str | None


class ToonflowRunMonitor:
    """Poll persisted runs and drive honest updates plus exactly-once delivery."""

    def __init__(
        self,
        store: RunTrackerStore,
        client: StatusClient,
        delivery: DeliverySink,
        *,
        poll_seconds: float = 15.0,
        delayed_after_seconds: float = 180.0,
        heartbeat_seconds: float = 300.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.client = client
        self.delivery = delivery
        self.poll_seconds = max(0.0, float(poll_seconds))
        self.delayed_after_seconds = max(
            1.0,
            float(delayed_after_seconds),
        )
        self.heartbeat_seconds = max(1.0, float(heartbeat_seconds))
        self.clock = clock

    async def run(self) -> None:
        while True:
            try:
                await self.reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Toonflow durable monitor tick failed")
            await asyncio.sleep(self.poll_seconds)

    async def reconcile_once(self) -> None:
        for record in self.store.list_active():
            try:
                run = await asyncio.to_thread(
                    self.client.get_run,
                    record.run_id,
                )
                observation = classify_run(
                    record,
                    run,
                    now=float(self.clock()),
                    delayed_after_seconds=self.delayed_after_seconds,
                    heartbeat_seconds=self.heartbeat_seconds,
                )
                current = self.store.reconcile(
                    record.run_id,
                    state=observation.state,
                    last_stage=observation.stage,
                    provider_updated_at=observation.provider_updated_at,
                    selected_sha256=observation.selected_sha256,
                    selected_path=observation.selected_path,
                    now=float(self.clock()),
                )
                if _delivery_is_uncertain(current, float(self.clock())):
                    if _heartbeat_due(
                        current,
                        float(self.clock()),
                        self.heartbeat_seconds,
                    ):
                        await self.delivery.send_update(
                            current,
                            (
                                f"ToonFlow run {current.run_id} finished, but "
                                "the previous upload outcome cannot be confirmed. "
                                "Automatic delivery is paused to avoid a duplicate."
                            ),
                        )
                        current = self.store.reconcile(
                            current.run_id,
                            state=current.state,
                            last_stage=current.last_stage,
                            provider_updated_at=current.provider_updated_at,
                            selected_sha256=current.selected_sha256,
                            selected_path=current.selected_path,
                            now=float(self.clock()),
                            last_user_update_at=float(self.clock()),
                        )
                    continue
                if observation.update_message:
                    await self.delivery.send_update(
                        current,
                        observation.update_message,
                    )
                    current = self.store.reconcile(
                        current.run_id,
                        state=current.state,
                        last_stage=current.last_stage,
                        provider_updated_at=current.provider_updated_at,
                        selected_sha256=current.selected_sha256,
                        selected_path=current.selected_path,
                        now=float(self.clock()),
                        last_user_update_at=float(self.clock()),
                    )
                if (
                    observation.selected_path
                    and observation.selected_sha256
                    and current.delivery_state is not DeliveryState.DELIVERED
                ):
                    await self._deliver_selected(
                        current,
                        observation.selected_path,
                        observation.selected_sha256,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Toonflow monitor could not reconcile %s",
                    record.run_id,
                )

    async def _deliver_selected(
        self,
        record: TrackingRecord,
        path_value: str,
        selected_sha256: str,
    ) -> None:
        path = Path(path_value).expanduser()
        try:
            if not path.is_absolute() or not path.is_file():
                raise ValueError("selected film is unavailable")
            digest = await asyncio.to_thread(_file_sha256, path)
            if digest != selected_sha256:
                raise ValueError("selected film checksum does not match")
        except (OSError, ValueError):
            was_failed = record.delivery_state is DeliveryState.FAILED
            now = float(self.clock())
            failed = self.store.fail_delivery(
                record.run_id,
                selected_sha256=selected_sha256,
                now=now,
            )
            if not was_failed or _heartbeat_due(
                record,
                now,
                self.heartbeat_seconds,
            ):
                await self.delivery.send_update(
                    failed,
                    (
                        f"ToonFlow run {record.run_id} completed, but artifact "
                        "validation failed. Delivery remains pending and no stale "
                        "or mismatched video was uploaded."
                    ),
                )
                self.store.reconcile(
                    failed.run_id,
                    state=failed.state,
                    last_stage=failed.last_stage,
                    provider_updated_at=failed.provider_updated_at,
                    selected_sha256=failed.selected_sha256,
                    selected_path=failed.selected_path,
                    now=now,
                    last_user_update_at=now,
                )
            return
        if not self.store.reserve_delivery(
            record.run_id,
            selected_sha256,
            now=float(self.clock()),
        ):
            return
        try:
            receipt = await self.delivery.send_video(
                record,
                path=str(path),
                caption=(
                    f"ToonFlow run {record.run_id} completed. "
                    "This is the current selected film."
                ),
            )
        except Exception:
            self.store.fail_delivery(
                record.run_id,
                selected_sha256=selected_sha256,
                now=float(self.clock()),
            )
            raise
        self.store.confirm_delivery(
            record.run_id,
            selected_sha256=selected_sha256,
            receipt_id=receipt,
            now=float(self.clock()),
        )


def classify_run(
    record: TrackingRecord,
    run: dict[str, Any],
    *,
    now: float,
    delayed_after_seconds: float,
    heartbeat_seconds: float,
) -> RunObservation:
    if str(run.get("run_id") or "") != record.run_id:
        raise ValueError("Toonflow status run identity mismatch")
    if int(run.get("project_id") or 0) != record.project_id:
        raise ValueError("Toonflow status project identity mismatch")
    provider_updated_at = _timestamp(run.get("updated_at"), record)
    raw_state = str(run.get("state") or "").casefold()
    stage = _stage(run, raw_state)
    selected_path, selected_sha256 = _selected_film(run)
    update_message: str | None = None

    if raw_state in {"succeeded", "completed"}:
        state = TrackingState.COMPLETED
        if record.state not in {
            TrackingState.COMPLETED,
            TrackingState.DELIVERY_PENDING,
        }:
            update_message = (
                f"ToonFlow run {record.run_id} completed production; "
                "the selected artifact is being validated for delivery."
            )
    elif raw_state == "failed":
        state = TrackingState.FAILED
        if record.state is not TrackingState.FAILED:
            update_message = (
                f"ToonFlow run {record.run_id} failed in {stage}. "
                "No alternate provider or duplicate run was started."
            )
    elif raw_state == "cancelled":
        state = TrackingState.CANCELLED
        if record.state is not TrackingState.CANCELLED:
            update_message = f"ToonFlow run {record.run_id} was cancelled."
    elif raw_state in {"accepted", "queued", "processing", "running"}:
        has_new_activity = provider_updated_at > record.provider_updated_at
        delayed = now - provider_updated_at >= delayed_after_seconds
        state = TrackingState.DELAYED if delayed else TrackingState.RUNNING
        if record.state is TrackingState.DELAYED and has_new_activity:
            update_message = (
                f"ToonFlow run {record.run_id} resumed provider activity "
                f"at stage {stage}."
            )
        elif delayed and (
            record.state is not TrackingState.DELAYED
            or _heartbeat_due(record, now, heartbeat_seconds)
        ):
            update_message = (
                f"ToonFlow run {record.run_id} is still tracked at stage "
                f"{stage}. No new provider activity has been confirmed yet; "
                "the monitor will keep checking."
            )
        elif stage != record.last_stage:
            update_message = (
                f"ToonFlow run {record.run_id} reached stage {stage}."
            )
    else:
        raise ValueError("Toonflow returned an unknown run state")

    return RunObservation(
        state=state,
        stage=stage,
        provider_updated_at=provider_updated_at,
        selected_path=selected_path,
        selected_sha256=selected_sha256,
        update_message=update_message,
    )


def _stage(run: dict[str, Any], raw_state: str) -> str:
    if raw_state in {"succeeded", "completed"}:
        return "completed"
    if raw_state in {"failed", "cancelled"}:
        return raw_state
    artifacts = run.get("artifacts")
    rows = artifacts if isinstance(artifacts, list) else []
    image_count = sum(
        1
        for item in rows
        if isinstance(item, dict) and item.get("owner_type") == "image"
    )
    video_count = sum(
        1
        for item in rows
        if isinstance(item, dict) and item.get("owner_type") == "video"
    )
    if video_count:
        return f"video_generation:{video_count}/10"
    if image_count:
        return f"storyboard_generation:{max(0, image_count - 1)}/5"
    return "planning"


def _selected_film(run: dict[str, Any]) -> tuple[str | None, str | None]:
    film = run.get("film")
    if not isinstance(film, dict):
        return None, None
    path = film.get("output_path")
    sha256 = film.get("sha256")
    if not isinstance(path, str) or not path.strip():
        return None, None
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(character not in "0123456789abcdef" for character in sha256)
    ):
        return None, None
    return path, sha256


def _timestamp(value: object, record: TrackingRecord) -> float:
    try:
        timestamp = float(value)
    except (TypeError, ValueError):
        return record.provider_updated_at
    if timestamp > 10_000_000_000:
        timestamp /= 1000.0
    return max(0.0, timestamp)


def _heartbeat_due(
    record: TrackingRecord,
    now: float,
    heartbeat_seconds: float,
) -> bool:
    last = record.last_user_update_at
    return last is None or now - last >= heartbeat_seconds


def _delivery_is_uncertain(
    record: TrackingRecord,
    now: float,
) -> bool:
    return (
        record.delivery_state is DeliveryState.IN_PROGRESS
        and record.delivery_reserved_at is not None
        and now - record.delivery_reserved_at
        >= _DELIVERY_UNCERTAIN_AFTER_SECONDS
    )


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()

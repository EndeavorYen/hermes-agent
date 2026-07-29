"""Durable run and delivery state for the Toonflow control plugin."""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_TERMINAL_TRACKING_STATES = frozenset(
    {"delivered", "failed", "cancelled"}
)
_DELIVERY_RESERVATION_TTL_SECONDS = 300.0


class TrackingState(StrEnum):
    ACCEPTED = "accepted"
    RUNNING = "running"
    DELAYED = "delayed"
    COMPLETED = "completed"
    DELIVERY_PENDING = "delivery_pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DeliveryState(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DELIVERED = "delivered"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class TrackingRecord:
    run_id: str
    project_id: int
    session_id: str
    platform: str
    chat_id: str
    thread_id: str
    state: TrackingState
    last_stage: str
    provider_updated_at: float
    selected_sha256: str | None
    selected_path: str | None
    delivery_state: DeliveryState
    delivery_receipt: str | None
    delivery_reserved_at: float | None
    created_at: float
    updated_at: float
    last_user_update_at: float | None

    @classmethod
    def new(
        cls,
        *,
        run_id: str,
        project_id: int,
        session_id: str,
        platform: str,
        chat_id: str,
        thread_id: str = "",
        state: TrackingState = TrackingState.ACCEPTED,
        now: float | None = None,
    ) -> TrackingRecord:
        timestamp = time.time() if now is None else float(now)
        return cls(
            run_id=_required_text(run_id, "run_id"),
            project_id=_positive_int(project_id, "project_id"),
            session_id=_required_text(session_id, "session_id"),
            platform=_required_text(platform, "platform"),
            chat_id=_required_text(chat_id, "chat_id"),
            thread_id=str(thread_id or ""),
            state=state,
            last_stage=state.value,
            provider_updated_at=timestamp,
            selected_sha256=None,
            selected_path=None,
            delivery_state=DeliveryState.PENDING,
            delivery_receipt=None,
            delivery_reserved_at=None,
            created_at=timestamp,
            updated_at=timestamp,
            last_user_update_at=None,
        )


class RunTrackerStore:
    """Small SQLite state machine owned entirely by the plugin."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            self.path.parent.chmod(0o700)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            self.path,
            check_same_thread=False,
            isolation_level=None,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS toonflow_run_tracking (
                run_id TEXT PRIMARY KEY,
                project_id INTEGER NOT NULL,
                session_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                thread_id TEXT NOT NULL,
                state TEXT NOT NULL,
                last_stage TEXT NOT NULL,
                provider_updated_at REAL NOT NULL,
                selected_sha256 TEXT,
                selected_path TEXT,
                delivery_state TEXT NOT NULL,
                delivery_receipt TEXT,
                delivery_reserved_at REAL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_user_update_at REAL
            )
            """
        )
        if os.name != "nt" and self.path.exists():
            self.path.chmod(0o600)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def enroll(self, record: TrackingRecord) -> TrackingRecord:
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO toonflow_run_tracking (
                    run_id, project_id, session_id, platform, chat_id,
                    thread_id, state, last_stage, provider_updated_at,
                    selected_sha256, selected_path, delivery_state,
                    delivery_receipt, delivery_reserved_at, created_at,
                    updated_at, last_user_update_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO NOTHING
                """,
                _record_values(record),
            )
            stored = self.get(record.run_id)
        if stored is None:
            raise RuntimeError("Toonflow tracking record was not persisted")
        return stored

    def get(self, run_id: str) -> TrackingRecord | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM toonflow_run_tracking WHERE run_id = ?",
                (_required_text(run_id, "run_id"),),
            ).fetchone()
        return _record_from_row(row) if row is not None else None

    def list_active(self) -> list[TrackingRecord]:
        placeholders = ", ".join("?" for _ in _TERMINAL_TRACKING_STATES)
        with self._lock:
            rows = self._connection.execute(
                f"""
                SELECT * FROM toonflow_run_tracking
                WHERE state NOT IN ({placeholders})
                ORDER BY created_at, run_id
                """,
                tuple(sorted(_TERMINAL_TRACKING_STATES)),
            ).fetchall()
        return [_record_from_row(row) for row in rows]

    def reconcile(
        self,
        run_id: str,
        *,
        state: TrackingState,
        last_stage: str,
        provider_updated_at: float,
        selected_sha256: str | None = None,
        selected_path: str | None = None,
        now: float | None = None,
        last_user_update_at: float | None = None,
    ) -> TrackingRecord:
        if selected_sha256 is not None and not _SHA256.fullmatch(selected_sha256):
            raise ValueError("selected_sha256 must be lowercase SHA-256")
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            current = self.get(run_id)
            if current is None:
                raise KeyError(run_id)
            delivery_state = current.delivery_state
            if selected_sha256 and current.selected_sha256 != selected_sha256:
                delivery_state = DeliveryState.PENDING
            self._connection.execute(
                """
                UPDATE toonflow_run_tracking
                SET state = ?, last_stage = ?, provider_updated_at = ?,
                    selected_sha256 = COALESCE(?, selected_sha256),
                    selected_path = COALESCE(?, selected_path),
                    delivery_state = ?, updated_at = ?,
                    last_user_update_at = COALESCE(?, last_user_update_at)
                WHERE run_id = ?
                """,
                (
                    state.value,
                    _required_text(last_stage, "last_stage"),
                    float(provider_updated_at),
                    selected_sha256,
                    selected_path,
                    delivery_state.value,
                    timestamp,
                    last_user_update_at,
                    run_id,
                ),
            )
            updated = self.get(run_id)
        if updated is None:
            raise RuntimeError("Toonflow tracking record disappeared")
        return updated

    def reserve_delivery(
        self,
        run_id: str,
        selected_sha256: str,
        *,
        now: float | None = None,
    ) -> bool:
        if not _SHA256.fullmatch(selected_sha256):
            raise ValueError("selected_sha256 must be lowercase SHA-256")
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                current = self.get(run_id)
                if (
                    current is None
                    or current.selected_sha256 != selected_sha256
                    or current.delivery_state is DeliveryState.DELIVERED
                ):
                    self._connection.execute("ROLLBACK")
                    return False
                reservation_is_live = (
                    current.delivery_state is DeliveryState.IN_PROGRESS
                    and current.delivery_reserved_at is not None
                    and timestamp - current.delivery_reserved_at
                    < _DELIVERY_RESERVATION_TTL_SECONDS
                )
                if reservation_is_live:
                    self._connection.execute("ROLLBACK")
                    return False
                self._connection.execute(
                    """
                    UPDATE toonflow_run_tracking
                    SET state = ?, delivery_state = ?,
                        delivery_reserved_at = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (
                        TrackingState.DELIVERY_PENDING.value,
                        DeliveryState.IN_PROGRESS.value,
                        timestamp,
                        timestamp,
                        run_id,
                    ),
                )
                self._connection.execute("COMMIT")
                return True
            except Exception:
                self._connection.execute("ROLLBACK")
                raise

    def confirm_delivery(
        self,
        run_id: str,
        *,
        selected_sha256: str,
        receipt_id: str,
        now: float | None = None,
    ) -> TrackingRecord:
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            current = self.get(run_id)
            if (
                current is None
                or current.selected_sha256 != selected_sha256
                or current.delivery_state is not DeliveryState.IN_PROGRESS
            ):
                raise ValueError("delivery confirmation does not match reservation")
            self._connection.execute(
                """
                UPDATE toonflow_run_tracking
                SET state = ?, last_stage = ?, delivery_state = ?,
                    delivery_receipt = ?, delivery_reserved_at = NULL,
                    updated_at = ?, last_user_update_at = ?
                WHERE run_id = ?
                """,
                (
                    TrackingState.DELIVERED.value,
                    TrackingState.DELIVERED.value,
                    DeliveryState.DELIVERED.value,
                    _required_text(receipt_id, "receipt_id"),
                    timestamp,
                    timestamp,
                    run_id,
                ),
            )
            delivered = self.get(run_id)
        if delivered is None:
            raise RuntimeError("Toonflow tracking record disappeared")
        return delivered

    def fail_delivery(
        self,
        run_id: str,
        *,
        selected_sha256: str,
        now: float | None = None,
    ) -> TrackingRecord:
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            current = self.get(run_id)
            if current is None or current.selected_sha256 != selected_sha256:
                raise ValueError("delivery failure does not match selected artifact")
            self._connection.execute(
                """
                UPDATE toonflow_run_tracking
                SET state = ?, delivery_state = ?,
                    delivery_reserved_at = NULL, updated_at = ?
                WHERE run_id = ?
                """,
                (
                    TrackingState.DELIVERY_PENDING.value,
                    DeliveryState.FAILED.value,
                    timestamp,
                    run_id,
                ),
            )
            failed = self.get(run_id)
        if failed is None:
            raise RuntimeError("Toonflow tracking record disappeared")
        return failed


def _record_values(record: TrackingRecord) -> tuple[object, ...]:
    return (
        record.run_id,
        record.project_id,
        record.session_id,
        record.platform,
        record.chat_id,
        record.thread_id,
        record.state.value,
        record.last_stage,
        record.provider_updated_at,
        record.selected_sha256,
        record.selected_path,
        record.delivery_state.value,
        record.delivery_receipt,
        record.delivery_reserved_at,
        record.created_at,
        record.updated_at,
        record.last_user_update_at,
    )


def _record_from_row(row: sqlite3.Row) -> TrackingRecord:
    return TrackingRecord(
        run_id=str(row["run_id"]),
        project_id=int(row["project_id"]),
        session_id=str(row["session_id"]),
        platform=str(row["platform"]),
        chat_id=str(row["chat_id"]),
        thread_id=str(row["thread_id"]),
        state=TrackingState(str(row["state"])),
        last_stage=str(row["last_stage"]),
        provider_updated_at=float(row["provider_updated_at"]),
        selected_sha256=(
            str(row["selected_sha256"])
            if row["selected_sha256"] is not None
            else None
        ),
        selected_path=(
            str(row["selected_path"])
            if row["selected_path"] is not None
            else None
        ),
        delivery_state=DeliveryState(str(row["delivery_state"])),
        delivery_receipt=(
            str(row["delivery_receipt"])
            if row["delivery_receipt"] is not None
            else None
        ),
        delivery_reserved_at=(
            float(row["delivery_reserved_at"])
            if row["delivery_reserved_at"] is not None
            else None
        ),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        last_user_update_at=(
            float(row["last_user_update_at"])
            if row["last_user_update_at"] is not None
            else None
        ),
    )


def _required_text(value: object, field: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field} must be non-empty")
    return normalized


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a positive integer") from None
    if parsed <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return parsed

"""Machine-local host adapter for the Raphael Edition upgrade transaction."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Any, Callable

from agent.raphael.upgrade import UpgradeManifest
from hermes_cli.raphael_cmd import enable_raphael_mode, raphael_setup_doctor


class LocalRaphaelUpgradeHost:
    def __init__(
        self,
        hermes_home: str | Path,
        *,
        snapshot_id: str,
        payload: bytes = b"",
        restart_gateway: Callable[[], None] | None = None,
        smoke: Callable[[int | None], None] | None = None,
    ):
        self.hermes_home = Path(hermes_home).expanduser().resolve()
        self.snapshot_id = _safe_snapshot_id(snapshot_id)
        self.payload = bytes(payload)
        self._restart_gateway = restart_gateway or _restart_launchd_gateway
        self._smoke = smoke or _default_runtime_smoke
        self._staging_dir: Path | None = None
        self._pre_restart_pid: int | None = None

    @property
    def snapshot_dir(self) -> Path:
        return self.hermes_home / "raphael" / "snapshots" / self.snapshot_id

    def run_phase(
        self, phase: str, manifest: UpgradeManifest
    ) -> dict[str, Any]:
        if phase == "preflight":
            if sys.platform != "darwin":
                raise RuntimeError("Raphael Edition v1 supports macOS only")
        elif phase == "resolve":
            self._validate_activation_plan(manifest)
        elif phase == "stage":
            self._validate_activation_plan(manifest)
            self._staging_dir = Path(tempfile.mkdtemp(prefix="raphael-edition-stage-"))
            (self._staging_dir / "activation-plan.json").write_bytes(self.payload)
        elif phase == "snapshot":
            self._create_snapshot()
        elif phase == "migrate":
            self._write_state_schema_marker(manifest)
        elif phase == "activate":
            result = enable_raphael_mode()
            if not result.enabled:
                raise RuntimeError(result.message)
            self._pre_restart_pid = _gateway_pid()
            self._restart_gateway()
        elif phase == "verify":
            result = raphael_setup_doctor()
            if not result.local_setup_ready:
                raise RuntimeError(result.message)
            self._smoke(self._pre_restart_pid)
        elif phase == "commit":
            self._write_version_marker(manifest)
            self._cleanup_staging()
        return {"phase": phase, "status": "passed"}

    def check_phase(
        self, phase: str, manifest: UpgradeManifest
    ) -> dict[str, Any]:
        if phase == "preflight" and sys.platform != "darwin":
            raise RuntimeError("Raphael Edition v1 supports macOS only")
        if phase in {"resolve", "stage", "migrate", "activate", "verify", "commit"}:
            self._validate_activation_plan(manifest)
        return {"phase": phase, "status": "passed"}

    def rollback(self, snapshot_id: str) -> dict[str, Any]:
        replacement: Path | None = None
        try:
            if _safe_snapshot_id(snapshot_id) != self.snapshot_id:
                raise RuntimeError("snapshot id does not match this transaction")
            metadata_path = self.snapshot_dir / "snapshot.json"
            if not metadata_path.is_file():
                raise RuntimeError(f"snapshot not found: {self.snapshot_id}")
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            replacement = self._prepare_state_restore()
            live_config = self._capture_live_config()
            try:
                self._restore_config(metadata)
                self._swap_raphael_state(replacement)
            except Exception:
                self._restore_captured_config(live_config)
                raise
            replacement = None
            previous_pid = _gateway_pid()
            try:
                self._restart_gateway()
                self._smoke(previous_pid)
            except Exception as exc:
                return {
                    "status": "restored_unverified",
                    "snapshot_id": self.snapshot_id,
                    "failure_class": type(exc).__name__,
                }
            return {"status": "passed", "snapshot_id": self.snapshot_id}
        finally:
            if replacement is not None and replacement.exists():
                shutil.rmtree(replacement)
            self._cleanup_staging()

    def abort(self) -> None:
        self._cleanup_staging()
        metadata_path = self.snapshot_dir / "snapshot.json"
        if self.snapshot_dir.exists() and not metadata_path.is_file():
            shutil.rmtree(self.snapshot_dir)

    def _create_snapshot(self) -> None:
        if self.snapshot_dir.exists():
            raise RuntimeError(f"snapshot already exists: {self.snapshot_id}")
        self.snapshot_dir.mkdir(parents=True)
        config_path = self.hermes_home / "config.yaml"
        if config_path.is_file():
            shutil.copy2(config_path, self.snapshot_dir / "config.yaml")
        raphael_home = self.hermes_home / "raphael"
        state_backup = self.snapshot_dir / "state"
        state_backup.mkdir()
        if raphael_home.is_dir():
            for child in raphael_home.iterdir():
                if child.name == "snapshots":
                    continue
                target = state_backup / child.name
                if child.is_dir():
                    shutil.copytree(child, target)
                else:
                    shutil.copy2(child, target)
        (self.snapshot_dir / "snapshot.json").write_text(
            json.dumps(
                {
                    "schema_version": "raphael.upgrade_snapshot.v1",
                    "snapshot_id": self.snapshot_id,
                    "config_present": config_path.is_file(),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def _prepare_state_restore(self) -> Path:
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        replacement = Path(
            tempfile.mkdtemp(prefix=".raphael-restore-", dir=self.hermes_home)
        )
        state_backup = self.snapshot_dir / "state"
        try:
            if state_backup.is_dir():
                for child in state_backup.iterdir():
                    target = replacement / child.name
                    if child.is_dir():
                        shutil.copytree(child, target)
                    else:
                        shutil.copy2(child, target)
        except Exception:
            shutil.rmtree(replacement)
            raise
        return replacement

    def _restore_config(self, metadata: dict[str, Any]) -> None:
        config_path = self.hermes_home / "config.yaml"
        if metadata.get("config_present") is not True:
            if config_path.exists():
                config_path.unlink()
            return
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".config-restore-", dir=self.hermes_home, delete=False
        ) as stream:
            staged_config = Path(stream.name)
        try:
            shutil.copy2(self.snapshot_dir / "config.yaml", staged_config)
            staged_config.replace(config_path)
        finally:
            if staged_config.exists():
                staged_config.unlink()

    def _capture_live_config(self) -> tuple[bytes | None, int | None]:
        config_path = self.hermes_home / "config.yaml"
        if not config_path.is_file():
            return None, None
        return config_path.read_bytes(), config_path.stat().st_mode

    def _restore_captured_config(
        self, captured: tuple[bytes | None, int | None]
    ) -> None:
        content, mode = captured
        config_path = self.hermes_home / "config.yaml"
        if content is None:
            if config_path.exists():
                config_path.unlink()
            return
        with tempfile.NamedTemporaryFile(
            prefix=".config-revert-", dir=self.hermes_home, delete=False
        ) as stream:
            stream.write(content)
            reverted_config = Path(stream.name)
        try:
            if mode is not None:
                reverted_config.chmod(mode)
            reverted_config.replace(config_path)
        finally:
            if reverted_config.exists():
                reverted_config.unlink()

    def _swap_raphael_state(self, replacement: Path) -> None:
        raphael_home = self.hermes_home / "raphael"
        backup_live = Path(
            tempfile.mkdtemp(prefix=".raphael-before-rollback-", dir=self.hermes_home)
        )
        backup_live.rmdir()
        raphael_home.replace(backup_live)
        replacement_installed = False
        try:
            replacement.replace(raphael_home)
            replacement_installed = True
            snapshots = backup_live / "snapshots"
            if snapshots.exists():
                snapshots.replace(raphael_home / "snapshots")
        except Exception:
            if replacement_installed and raphael_home.exists():
                failed_restore = Path(
                    tempfile.mkdtemp(
                        prefix=".raphael-failed-restore-", dir=self.hermes_home
                    )
                )
                failed_restore.rmdir()
                raphael_home.replace(failed_restore)
                backup_live.replace(raphael_home)
                shutil.rmtree(failed_restore)
            elif backup_live.exists():
                backup_live.replace(raphael_home)
            raise
        shutil.rmtree(backup_live, ignore_errors=True)

    def _write_version_marker(self, manifest: UpgradeManifest) -> None:
        raphael_home = self.hermes_home / "raphael"
        raphael_home.mkdir(parents=True, exist_ok=True)
        (raphael_home / "edition-version.json").write_text(
            json.dumps(
                {
                    "schema_version": "raphael.edition_version.v1",
                    "raphael_version": manifest.raphael_version,
                    "runtime_api": manifest.runtime_api,
                    "state_schema": manifest.state_schema,
                    "activated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def _write_state_schema_marker(self, manifest: UpgradeManifest) -> None:
        raphael_home = self.hermes_home / "raphael"
        raphael_home.mkdir(parents=True, exist_ok=True)
        (raphael_home / "state-schema.json").write_text(
            json.dumps(
                {
                    "schema_version": "raphael.state_schema_marker.v1",
                    "state_schema": manifest.state_schema,
                    "migrated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def _validate_activation_plan(self, manifest: UpgradeManifest) -> dict[str, Any]:
        try:
            plan = json.loads(self.payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError("activation plan must be valid UTF-8 JSON") from exc
        expected = {
            "kind": "bundled_raphael_activation",
            "raphael_version": manifest.raphael_version,
            "runtime_api": manifest.runtime_api,
            "state_schema": manifest.state_schema,
        }
        if not isinstance(plan, dict) or any(plan.get(key) != value for key, value in expected.items()):
            raise RuntimeError("activation plan does not match the trusted manifest")
        return plan

    def _cleanup_staging(self) -> None:
        if self._staging_dir is not None and self._staging_dir.exists():
            shutil.rmtree(self._staging_dir)
        self._staging_dir = None


def _safe_snapshot_id(value: str) -> str:
    text = str(value or "").strip()
    if not text or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in text):
        raise ValueError("snapshot id contains unsafe characters")
    return text


def _restart_launchd_gateway() -> None:
    from hermes_cli.gateway import launchd_restart

    launchd_restart()


def _gateway_pid() -> int | None:
    from gateway.status import get_running_pid

    return get_running_pid()


def _default_runtime_smoke(previous_pid: int | None) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current_pid = _gateway_pid()
        if current_pid is not None and (
            previous_pid is None or current_pid != previous_pid
        ):
            return
        time.sleep(0.2)
    raise RuntimeError("new gateway process smoke failed after restart")


__all__ = ["LocalRaphaelUpgradeHost"]

"""Machine-local host adapter for the Raphael Edition upgrade transaction."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
from typing import Any, Callable

from agent.raphael.upgrade import UpgradeManifest
from hermes_cli.raphael_cmd import enable_raphael_mode, raphael_setup_doctor


class LocalRaphaelUpgradeHost:
    def __init__(
        self,
        hermes_home: str | Path,
        *,
        snapshot_id: str,
        restart_gateway: Callable[[], None] | None = None,
    ):
        self.hermes_home = Path(hermes_home).expanduser().resolve()
        self.snapshot_id = _safe_snapshot_id(snapshot_id)
        self._restart_gateway = restart_gateway or _restart_launchd_gateway

    @property
    def snapshot_dir(self) -> Path:
        return self.hermes_home / "raphael" / "snapshots" / self.snapshot_id

    def run_phase(
        self, phase: str, manifest: UpgradeManifest
    ) -> dict[str, Any]:
        if phase == "preflight":
            if sys.platform != "darwin":
                raise RuntimeError("Raphael Edition v1 supports macOS only")
        elif phase == "snapshot":
            self._create_snapshot()
        elif phase == "activate":
            result = enable_raphael_mode()
            if not result.enabled:
                raise RuntimeError(result.message)
            self._restart_gateway()
        elif phase == "verify":
            result = raphael_setup_doctor()
            if not result.local_setup_ready:
                raise RuntimeError(result.message)
        elif phase == "commit":
            self._write_version_marker(manifest)
        return {"phase": phase, "status": "passed"}

    def rollback(self, snapshot_id: str) -> dict[str, Any]:
        if _safe_snapshot_id(snapshot_id) != self.snapshot_id:
            raise RuntimeError("snapshot id does not match this transaction")
        metadata_path = self.snapshot_dir / "snapshot.json"
        if not metadata_path.is_file():
            raise RuntimeError(f"snapshot not found: {self.snapshot_id}")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        config_backup = self.snapshot_dir / "config.yaml"
        config_path = self.hermes_home / "config.yaml"
        if metadata.get("config_present") is True:
            shutil.copy2(config_backup, config_path)
        elif config_path.exists():
            config_path.unlink()
        state_backup = self.snapshot_dir / "state"
        raphael_home = self.hermes_home / "raphael"
        if raphael_home.is_dir():
            for child in raphael_home.iterdir():
                if child.name == "snapshots":
                    continue
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        if state_backup.is_dir():
            for child in state_backup.iterdir():
                target = raphael_home / child.name
                if target.is_dir():
                    shutil.rmtree(target)
                elif target.exists():
                    target.unlink()
                if child.is_dir():
                    shutil.copytree(child, target)
                else:
                    shutil.copy2(child, target)
        self._restart_gateway()
        return {"status": "passed", "snapshot_id": self.snapshot_id}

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


def _safe_snapshot_id(value: str) -> str:
    text = str(value or "").strip()
    if not text or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in text):
        raise ValueError("snapshot id contains unsafe characters")
    return text


def _restart_launchd_gateway() -> None:
    from hermes_cli.gateway import launchd_restart

    launchd_restart()


__all__ = ["LocalRaphaelUpgradeHost"]

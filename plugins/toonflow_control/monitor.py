"""Durable, provider-neutral continuation state for the ToonFlow plugin."""

from __future__ import annotations

import json
from pathlib import Path


class ContinuationStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def record(self, run_id: str, status: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"run_id": run_id, "status": status}), encoding="utf-8")

    def resume(self, run_id: str) -> dict[str, object]:
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("run_id") != run_id:
            raise ValueError("unknown ToonFlow run")
        return {"run_id": run_id, "status": payload["status"], "continuation": True}

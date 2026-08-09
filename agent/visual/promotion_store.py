"""Small durable boundary for audited visual-policy promotions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class PromotionStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def promote(self, record: dict[str, Any]) -> dict[str, Any]:
        from scripts.visual_scheduled_self_validation import validate_promotion

        result = {**record, **validate_promotion(record)}
        if result["promotable"]:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps([*self.records(), result]), encoding="utf-8")
        return result

    def records(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return list(json.loads(self.path.read_text(encoding="utf-8")))

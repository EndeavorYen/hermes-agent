"""Fail-closed policy for durable visual-learning promotion."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def validate_promotion(record: Mapping[str, Any]) -> dict[str, object]:
    if not record.get("rollback") or not record.get("audit_evidence"):
        return {"promotable": False, "reason": "missing rollback or audit evidence"}
    return {"promotable": bool(float(record.get("confidence", 0)) >= 0.8), "reason": "confidence gate"}

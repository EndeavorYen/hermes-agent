from __future__ import annotations


def test_scheduled_validation_rejects_learning_promotion_without_audit_or_rollback() -> None:
    from scripts.visual_scheduled_self_validation import validate_promotion

    assert validate_promotion({"confidence": 0.9}) == {"promotable": False, "reason": "missing rollback or audit evidence"}

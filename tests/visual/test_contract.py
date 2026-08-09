from __future__ import annotations


def test_image_first_delivery_selects_one_current_source_and_keeps_geometry() -> None:
    from agent.visual import build_visual_delivery

    delivery = build_visual_delivery(
        [
            {"artifact": "old.png", "score": 0.2, "width": 640, "height": 480},
            {"artifact": "selected.png", "score": 0.9, "width": 1080, "height": 1920},
        ],
        include_video=True,
    )

    assert delivery["selected"]["artifact"] == "selected.png"
    assert delivery["delivery_manifest"] == [
        {"artifact": "selected.png", "selected_current": True, "kind": "image", "geometry": {"width": 1080, "height": 1920}},
        {"source_artifact": "selected.png", "selected_current": True, "kind": "video", "geometry": {"width": 1080, "height": 1920}},
    ]


def test_unavailable_visual_delivery_has_no_stale_artifact() -> None:
    from agent.visual import build_visual_delivery

    assert build_visual_delivery([]) == {"status": "unavailable", "delivery_manifest": []}


def test_promotion_service_persists_only_auditable_rollbackable_records(tmp_path) -> None:
    from agent.visual.promotion_store import PromotionStore

    store = PromotionStore(tmp_path / "promotions.json")
    assert store.promote({"confidence": 0.9})["promotable"] is False
    accepted = store.promote({"confidence": 0.9, "rollback": "disable", "audit_evidence": "fixture"})
    assert accepted["promotable"] is True
    assert store.records() == [accepted]

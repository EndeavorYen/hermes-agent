from __future__ import annotations


def test_visual_package_separates_provider_health_from_aesthetic_review() -> None:
    from tools.visual_package_tool import build_visual_package

    result = build_visual_package(
        [{"artifact": "winner.png", "score": 0.8, "width": 800, "height": 600}],
        provider_health={"available": False, "reason": "quota"},
        aesthetic_review={"score": 0.8, "issues": []},
    )

    assert result["provider_health"] == {"available": False, "reason": "quota"}
    assert result["aesthetic_review"] == {"score": 0.8, "issues": []}
    assert result["delivery_manifest"][0]["artifact"] == "winner.png"


def test_registered_package_dispatches_registered_fake_image_and_video_tools() -> None:
    import json
    from tools.registry import registry
    import tools.visual_package_tool  # noqa: F401

    image_calls = []
    registry.register("task9_fake_image", "task9", {"name": "task9_fake_image"}, lambda _args, **_kw: image_calls.append(_args) or json.dumps({"artifact": "chosen.png", "score": 0.9, "width": 1200, "height": 800}), requires_env=[])
    registry.register("task9_fake_video", "task9", {"name": "task9_fake_video"}, lambda args, **_kw: json.dumps({"video": "clip.mp4", "source": args["image"]}), requires_env=[])
    result = json.loads(registry.dispatch("visual_package_generate", {"image_tool": "task9_fake_image", "video_tool": "task9_fake_video", "run_stamp": "run-9"}))

    assert result["selected"]["artifact"] == "chosen.png"
    assert len(image_calls) == 3
    assert result["delivery_manifest"] == [
        {"artifact": "chosen.png", "selected_current": True, "kind": "image", "geometry": {"width": 1200, "height": 800}, "run_stamp": "run-9"},
        {"artifact": "clip.mp4", "source_artifact": "chosen.png", "selected_current": True, "kind": "video", "geometry": {"width": 1200, "height": 800}, "run_stamp": "run-9"},
    ]


def test_package_ranks_current_candidates_and_rejects_stale_run_stamp(tmp_path) -> None:
    import json
    from tools.registry import registry
    import tools.visual_package_tool  # noqa: F401
    images = iter([
        {"artifact": "unhealthy.png", "score": 1.0, "width": 4, "height": 3, "run_stamp": "run-current", "provider_health": {"available": False, "reason": "quota"}},
        {"artifact": "current-loser.png", "score": 0.2, "width": 4, "height": 3, "run_stamp": "run-current"},
        {"artifact": "stale.png", "score": 1.0, "width": 1, "height": 1, "run_stamp": "old"},
        {"artifact": "winner.png", "score": 0.8, "width": 16, "height": 9, "run_stamp": "run-current"},
    ])
    calls = []
    registry.register("task9_rank_image", "task9", {"name": "task9_rank_image"}, lambda _args, **_kw: json.dumps(next(images)), requires_env=[])
    registry.register("task9_rank_video", "task9", {"name": "task9_rank_video"}, lambda args, **_kw: calls.append(args) or json.dumps({"video": "winner.mp4"}), requires_env=[])
    result = json.loads(registry.dispatch("visual_package_generate", {"image_tool": "task9_rank_image", "video_tool": "task9_rank_video", "candidate_count": 4, "run_stamp": "run-current", "promotion_store": str(tmp_path / "promotions.json"), "promotion": {"confidence": 0.9, "rollback": "disable", "audit_evidence": "fixture"}}))
    assert result["selected"]["artifact"] == "winner.png"
    assert {candidate["artifact"] for candidate in result["rejected_candidates"]} == {"stale.png", "unhealthy.png"}
    assert [candidate["artifact"] for candidate in result["ranked"]] == ["winner.png", "current-loser.png"]
    assert calls == [{"image": "winner.png", "width": 16, "height": 9}]
    assert result["promotion"]["promotable"] is True

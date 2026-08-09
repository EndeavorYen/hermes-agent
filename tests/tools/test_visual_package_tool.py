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

    registry.register("task9_fake_image", "task9", {"name": "task9_fake_image"}, lambda _args, **_kw: json.dumps({"artifact": "chosen.png", "score": 0.9, "width": 1200, "height": 800}), requires_env=[])
    registry.register("task9_fake_video", "task9", {"name": "task9_fake_video"}, lambda args, **_kw: json.dumps({"video": "clip.mp4", "source": args["image"]}), requires_env=[])
    result = json.loads(registry.dispatch("visual_package_generate", {"image_tool": "task9_fake_image", "video_tool": "task9_fake_video", "run_stamp": "run-9"}))

    assert result["selected"]["artifact"] == "chosen.png"
    assert result["delivery_manifest"] == [
        {"artifact": "chosen.png", "selected_current": True, "kind": "image", "geometry": {"width": 1200, "height": 800}, "run_stamp": "run-9"},
        {"artifact": "clip.mp4", "source_artifact": "chosen.png", "selected_current": True, "kind": "video", "geometry": {"width": 1200, "height": 800}, "run_stamp": "run-9"},
    ]

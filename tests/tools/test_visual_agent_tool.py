from __future__ import annotations


def test_natural_request_hands_off_to_visual_package_contract() -> None:
    from tools.visual_agent_tool import visual_agent_handoff

    result = visual_agent_handoff("make an image and a short video", [{"artifact": "source.png", "score": 1.0}])

    assert result["natural_request"] == "make an image and a short video"
    assert result["delivery_manifest"][1]["source_artifact"] == "source.png"


def test_registered_visual_agent_dispatches_to_registered_package() -> None:
    import json
    from tools.registry import registry
    import tools.visual_agent_tool  # noqa: F401
    import tools.visual_package_tool  # noqa: F401

    registry.register("task9_agent_image", "task9", {"name": "task9_agent_image"}, lambda _args, **_kw: json.dumps({"artifact": "agent.png", "score": 1, "width": 4, "height": 3}), requires_env=[])
    registry.register("task9_agent_video", "task9", {"name": "task9_agent_video"}, lambda args, **_kw: json.dumps({"video": "agent.mp4", "source": args["image"]}), requires_env=[])
    result = json.loads(registry.dispatch("visual_agent_generate", {"prompt": "make an image and short video", "image_tool": "task9_agent_image", "video_tool": "task9_agent_video"}))
    assert result["natural_request"] == "make an image and short video"
    assert result["delivery_manifest"][1]["source_artifact"] == "agent.png"

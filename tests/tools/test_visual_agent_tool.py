from __future__ import annotations


def test_natural_request_hands_off_to_visual_package_contract() -> None:
    from tools.visual_agent_tool import visual_agent_handoff

    result = visual_agent_handoff("make an image and a short video", [{"artifact": "source.png", "score": 1.0}])

    assert result["natural_request"] == "make an image and a short video"
    assert result["delivery_manifest"][1]["source_artifact"] == "source.png"

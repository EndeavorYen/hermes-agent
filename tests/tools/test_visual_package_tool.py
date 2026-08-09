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

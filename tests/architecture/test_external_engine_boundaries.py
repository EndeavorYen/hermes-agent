from __future__ import annotations

import ast
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
EXTERNAL_ENGINE_ROOTS = (
    REPO_ROOT / "agent" / "turn_control.py",
    REPO_ROOT / "agent" / "visual",
    REPO_ROOT / "tools" / "visual_agent_tool.py",
    REPO_ROOT / "tools" / "visual_package_tool.py",
    REPO_ROOT / "plugins" / "story_video",
    REPO_ROOT / "plugins" / "toonflow_control",
)
FORBIDDEN_IMPORTS = ("gateway.run", "agent.conversation_loop", "agent.turn_finalizer")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
            imports.update(f"{node.module}.{alias.name}" for alias in node.names)
    return imports


def _engine_paths() -> list[Path]:
    paths: list[Path] = []
    for root in EXTERNAL_ENGINE_ROOTS:
        paths.extend(root.rglob("*.py") if root.is_dir() else [root])
    return paths


def test_external_engines_import_only_public_turn_and_tool_contracts() -> None:
    assert (REPO_ROOT / "agent" / "turn_control.py").is_file()
    assert all(root.exists() for root in EXTERNAL_ENGINE_ROOTS)
    offenders = {
        str(path.relative_to(REPO_ROOT)): sorted(
            module for module in _imports(path) if module in FORBIDDEN_IMPORTS
        )
        for path in _engine_paths()
    }
    assert {path: imports for path, imports in offenders.items() if imports} == {}


def test_import_normalization_rejects_each_gateway_and_lifecycle_bypass(tmp_path: Path) -> None:
    for source in (
        "import gateway.run as route",
        "from gateway import run as route",
        "from agent import conversation_loop as loop",
        "from agent.turn_finalizer import finalize_turn",
    ):
        path = tmp_path / "bypass.py"
        path.write_text(source, encoding="utf-8")
        imports = _imports(path)
        assert any(module in FORBIDDEN_IMPORTS for module in imports)


def test_story_video_requests_visual_keyframes_through_registered_tool() -> None:
    from plugins.story_video import request_selected_keyframes

    calls: list[dict[str, object]] = []
    result = request_selected_keyframes(
        [{"shot_id": "s1", "selected_source": "source-a"}, {"shot_id": "s2", "selected_source": "source-b"}],
        lambda request: calls.append(request) or {"success": True, "artifact": request["selected_source"]},
    )

    assert [call["shot_id"] for call in calls] == ["s1", "s2"]
    assert result == [{"success": True, "artifact": "source-a"}, {"success": True, "artifact": "source-b"}]


def test_toonflow_uses_plugin_contract_not_gateway_internals() -> None:
    from plugins.toonflow_control import register

    tools: list[str] = []

    class Context:
        def register_tool(self, *, name: str, **_kwargs: object) -> None:
            tools.append(name)

    register(Context())
    assert tools == ["toonflow_capabilities", "toonflow_run_status"]

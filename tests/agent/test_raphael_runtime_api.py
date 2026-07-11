from __future__ import annotations

import ast
from pathlib import Path

import pytest


def test_current_version_contract_is_compatible_with_this_runtime():
    from agent.raphael.runtime_api import current_version_contract

    contract = current_version_contract()

    assert contract.raphael_version == "1.0.0"
    assert contract.runtime_api == 1
    assert contract.state_schema == 2
    assert contract.assert_compatible(
        hermes_version="2026.7.7.2",
        runtime_api=1,
        state_schema=2,
    ) is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"runtime_api": 2}, "runtime API"),
        ({"state_schema": 3}, "state schema"),
        ({"hermes_version": "2026.8.0"}, "Hermes version"),
    ],
)
def test_version_contract_rejects_incompatible_runtime(kwargs, message):
    from agent.raphael.runtime_api import RaphaelCompatibilityError
    from agent.raphael.runtime_api import current_version_contract

    values = {
        "hermes_version": "2026.7.7.2",
        "runtime_api": 1,
        "state_schema": 2,
        **kwargs,
    }

    with pytest.raises(RaphaelCompatibilityError, match=message):
        current_version_contract().assert_compatible(**values)


def test_bundled_plugin_imports_only_the_public_runtime_facade():
    plugin_path = Path(__file__).parents[2] / "plugins" / "raphael" / "__init__.py"
    tree = ast.parse(plugin_path.read_text(encoding="utf-8"))
    private_imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(("agent.", "hermes_cli.")):
                private_imports.append(node.module)

    assert private_imports == ["agent.raphael.runtime_api"]


def test_version_contract_enforces_its_declared_hermes_range():
    from agent.raphael.runtime_api import (
        RaphaelCompatibilityError,
        RaphaelVersionContract,
    )

    contract = RaphaelVersionContract(
        raphael_version="2.0.0",
        runtime_api=1,
        requires_hermes=">=2026.6,<2026.7",
        state_schema=2,
    )

    with pytest.raises(RaphaelCompatibilityError, match="Hermes version"):
        contract.assert_compatible(
            hermes_version="2026.7.7.2", runtime_api=1, state_schema=2
        )


def test_runtime_facade_exports_only_versioned_plugin_operations():
    from agent.raphael import runtime_api

    assert set(runtime_api.__all__) == {
        "RAPHAEL_RUNTIME_API_VERSION",
        "RAPHAEL_STATE_SCHEMA_VERSION",
        "RAPHAEL_VERSION",
        "RaphaelCompatibilityError",
        "RaphaelVersionContract",
        "build_plugin_observation",
        "current_version_contract",
        "disable_plugin_mode",
        "enable_plugin_mode",
        "plugin_doctor",
        "plugin_effective_enabled",
        "render_plugin_skill_summary",
        "render_plugin_status",
        "scan_plugin_shadow_opportunities",
    }
    assert not hasattr(runtime_api, "cfg_get")
    assert not hasattr(runtime_api, "load_config")
    assert not hasattr(runtime_api, "read_raw_config")

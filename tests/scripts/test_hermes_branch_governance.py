"""Contracts for the Hermes fork-local branch governance edge."""

from __future__ import annotations

import importlib.util
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "hermes_branch_governance.py"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
HISTORY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "history-check.yml"
CONTRIBUTOR_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "contributor-check.yml"


def _load_guard():
    spec = importlib.util.spec_from_file_location("hermes_branch_governance", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_local_pr_base_is_local_main():
    guard = _load_guard()

    assert guard.required_pr_base("upgrade/v2026.8.3") == "local/main"
    assert guard.required_pr_base("upstream/fix/xai/error-classification") == "main"


def test_ci_keeps_fork_integration_on_local_main_and_uses_event_base():
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    history = HISTORY_WORKFLOW.read_text(encoding="utf-8")
    contributor = CONTRIBUTOR_WORKFLOW.read_text(encoding="utf-8")

    assert "branches: [main, local/main]" in workflow
    for reusable in ("history-check.yml", "contributor-check.yml"):
        assert f"uses: ./.github/workflows/{reusable}" in workflow
    assert "base_ref: ${{ github.event.pull_request.base.ref" in workflow
    assert "base_sha: ${{ github.event.pull_request.base.sha" in workflow
    for reusable in (history, contributor):
        assert "workflow_call:" in reusable
        assert "base_ref:" in reusable
        assert "base_sha:" in reusable
        assert 'git merge-base "$BASE_SHA" HEAD' in reusable
        assert "origin/main" not in reusable

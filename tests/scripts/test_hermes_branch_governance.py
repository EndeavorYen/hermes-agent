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
    assert "head_sha: ${{ github.event.pull_request.head.sha || github.sha }}" in workflow
    for reusable in (history, contributor):
        assert "workflow_call:" in reusable
        assert "base_ref:" in reusable
        assert "base_sha:" in reusable
        assert "head_sha:" in reusable
        assert "origin/main" not in reusable


def test_reusable_workflows_treat_dynamic_refs_as_data_not_shell_source():
    """A hostile branch name must never be expanded into a shell ``run`` body."""
    for workflow_path in (HISTORY_WORKFLOW, CONTRIBUTOR_WORKFLOW):
        workflow = workflow_path.read_text(encoding="utf-8")
        run_body = workflow.split("run: |", 1)[1]

        assert "${{ inputs.base_ref }}" not in run_body
        assert "${{ inputs.base_sha }}" not in run_body
        assert "BASE_REF: ${{ inputs.base_ref }}" in workflow
        assert "BASE_SHA: ${{ inputs.base_sha }}" in workflow
        assert 'git check-ref-format --branch "$BASE_REF"' in run_body
        assert "refs/heads/$BASE_REF" in run_body


def test_history_check_compares_explicit_pr_head_not_checkout_merge_ref():
    """A disconnected PR head must not be hidden by GitHub's synthetic merge ref."""
    history = HISTORY_WORKFLOW.read_text(encoding="utf-8")

    assert "HEAD_SHA: ${{ inputs.head_sha }}" in history
    assert "ref: ${{ inputs.head_sha }}" in history
    assert 'git merge-base -- "$BASE_SHA" "$HEAD_SHA"' in history
    assert 'git merge-base "$BASE_SHA" HEAD' not in history
    assert "configured PR base" in history
    assert "history is disconnected from main" not in history


def test_validate_push_protocol_lines_enforce_origin_and_protected_branches(monkeypatch):
    """The pre-push protocol gate must enforce routing and update semantics."""
    guard = _load_guard()
    sha = "a" * 40

    assert guard.validate_push(
        "origin", "refs/heads/upgrade/v2026.8.3", sha,
        "refs/heads/upgrade/v2026.8.3", guard.ZERO_SHA,
    ) is None
    assert guard.validate_push(
        "origin", "refs/heads/fix/ci/dynamic-base", sha,
        "refs/heads/fix/ci/dynamic-base", guard.ZERO_SHA,
    ) is None
    assert "upstream" in guard.validate_push(
        "upstream", "refs/heads/fix/ci/dynamic-base", sha,
        "refs/heads/fix/ci/dynamic-base", guard.ZERO_SHA,
    )
    assert "not approved" in guard.validate_push(
        "fork", "refs/heads/fix/ci/dynamic-base", sha,
        "refs/heads/fix/ci/dynamic-base", guard.ZERO_SHA,
    )
    assert "protected branch" in guard.validate_push(
        "origin", "refs/heads/local/main", guard.ZERO_SHA,
        "refs/heads/local/main", sha,
    )
    assert "permitted archive tag" in guard.validate_push(
        "origin", "refs/tags/v2026.8.3", sha,
        "refs/tags/v2026.8.3", guard.ZERO_SHA,
    )

    monkeypatch.setattr(guard, "is_fast_forward", lambda _remote, _local: False)
    assert "non-fast-forward" in guard.validate_push(
        "origin", "refs/heads/local/main", sha,
        "refs/heads/local/main", "b" * 40,
    )

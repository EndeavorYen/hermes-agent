import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.hermes_upgrade_inventory import (
    InventoryRow,
    ManifestRow,
    collect_inventory,
    inventory_json,
    validate_conflicts,
    validate_manifest,
    validate_row,
)


REQUIRED_AUDIT_PATHS = {
    ".github/workflows/ci.yml",
    "agent/codex_runtime.py",
    "agent/codex_responses_adapter.py",
    "agent/memory_manager.py",
    "agent/memory_provider.py",
    "agent/turn_finalizer.py",
    "agent/transports/codex_app_server.py",
    "agent/transports/codex_app_server_session.py",
    "cron/scheduler.py",
    "gateway/delivery.py",
    "gateway/delivery_ledger.py",
    "gateway/readiness.py",
    "gateway/run.py",
    "hermes_cli/config.py",
    "hermes_cli/config_migrations.py",
    "hermes_cli/service_manager.py",
    "plugins/platforms/slack/adapter.py",
    "scripts/run_tests.sh",
    "tools/image_generation_tool.py",
    "tools/send_message_tool.py",
    "tools/video_generation_tool.py",
}


def _repo_with_evidence(tmp_path, *, extra_paths=()):
    repo = tmp_path / "repo"
    repo.mkdir()
    for command in (
        ["git", "init", str(repo)],
        ["git", "-C", str(repo), "config", "user.email", "tests@example.com"],
        ["git", "-C", str(repo), "config", "user.name", "Tests"],
    ):
        subprocess.run(command, check=True, capture_output=True, text=True)
    for relative_path in (
        "agent/source.py",
        "agent/target.py",
        "docs/target.md",
        "tests/target_test.py",
        "runtime/wiring.py",
        "tests/pristine_test.py",
    ) + tuple(extra_paths):
        path = repo / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# evidence\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "evidence"],
        check=True,
        capture_output=True,
        text=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return repo, sha


def _upstream_equivalent_row(retained_paths):
    return ManifestRow(
        contract_id="equivalent",
        classification="upstream-equivalent",
        callers=["HEAD:agent/source.py->HEAD:agent/target.py"],
        retained_paths=retained_paths,
        tests=["tests/target_test.py"],
        runtime_evidence="runtime/wiring.py",
        privacy="versionable",
        exit_condition="upstream owns the behavior",
        upstream_code_paths=["HEAD:agent/target.py"],
        upstream_docs_paths=["HEAD:docs/target.md"],
        upstream_tests=["HEAD:tests/target_test.py"],
        runtime_wiring_paths=["HEAD:runtime/wiring.py"],
    )


def test_upstream_equivalent_allows_private_like_paths_tracked_at_target(tmp_path):
    repo, sha = _repo_with_evidence(
        tmp_path,
        extra_paths=(".env.example", "infographic/source/infographic.png"),
    )

    assert validate_row(
        _upstream_equivalent_row([".env.example", "infographic/source/infographic.png"]),
        repo_root=repo,
        repo=repo,
        target_sha=sha,
    ).errors == []


def test_upstream_equivalent_rejects_private_like_path_not_tracked_at_target(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    untracked_media = repo / "infographic" / "untracked.png"
    untracked_media.parent.mkdir()
    untracked_media.write_text("not in target\n")

    assert validate_row(
        _upstream_equivalent_row(["infographic/untracked.png"]),
        repo_root=repo,
        repo=repo,
        target_sha=sha,
    ).errors == [
        "equivalent: upstream-equivalent private retained path is not tracked at target 'infographic/untracked.png'"
    ]


def _write_discard_manifest(path, *, retained_path, privacy="local-only", runtime_evidence="evidence://discard.json"):
    path.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        f"| discarded-local-artifact | discard | | {retained_path} | | {runtime_evidence} | {privacy} | not ported | | | | | | |\n"
    )


def _write_discard_evidence(evidence_root, sha, **overrides):
    payload = {
        "kind": "local-zero-caller-search",
        "base_sha": sha,
        "target_sha": sha,
        "command": "git grep -n -- .env",
        "query": ".env",
        "searched_scopes": ["agent", "gateway"],
        "current_callers": [],
        "conclusion": "zero-callers",
    }
    payload.update(overrides)
    evidence_root.mkdir(exist_ok=True)
    (evidence_root / "discard.json").write_text(json.dumps(payload))


def _discard_inventory(path, retained_path):
    path.write_text(
        inventory_json([InventoryRow(retained_path, "local", "A", False)])
    )


def test_discard_private_path_requires_inventory_backed_zero_caller_evidence_via_cli(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    manifest = tmp_path / "manifest.md"
    inventory = tmp_path / "inventory.json"
    evidence_root = tmp_path / "evidence"
    _write_discard_manifest(manifest, retained_path=".env")
    _discard_inventory(inventory, ".env")
    _write_discard_evidence(evidence_root, sha)

    completed = subprocess.run(
        [
            sys.executable,
            "scripts/hermes_upgrade_inventory.py",
            "validate-manifest",
            str(manifest),
            "--inventory",
            str(inventory),
            "--repo",
            str(repo),
            "--evidence-root",
            str(evidence_root),
            "--base-sha",
            sha,
            "--target-sha",
            sha,
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""


@pytest.mark.parametrize(
    ("retained_path", "privacy", "evidence_overrides", "expected"),
    [
        (
            ".env",
            "local-only",
            None,
            "discarded-local-artifact: discard private retained path not in non-deleted local inventory '.env'",
        ),
        (
            ".env",
            "versionable",
            None,
            "discarded-local-artifact: discard private retained paths require local-only/not-ported privacy",
        ),
        (
            ".env",
            "local-only",
            None,
            "discarded-local-artifact: missing discard zero-caller search evidence",
        ),
        (
            ".env",
            "local-only",
            {"kind": "unexpected"},
            "discarded-local-artifact: malformed discard zero-caller search evidence 'evidence://discard.json'",
        ),
        (
            ".env",
            "local-only",
            {"query": " "},
            "discarded-local-artifact: malformed discard zero-caller search evidence 'evidence://discard.json'",
        ),
        (
            ".env",
            "local-only",
            {"base_sha": "other"},
            "discarded-local-artifact: discard zero-caller evidence SHA pair does not match validation context",
        ),
        (
            ".env",
            "local-only",
            {"current_callers": ["agent/runtime.py"]},
            "discarded-local-artifact: discard zero-caller evidence current_callers must be empty",
        ),
    ],
)
def test_discard_private_path_rejects_arbitrary_or_bad_evidence(
    tmp_path, retained_path, privacy, evidence_overrides, expected
):
    repo, sha = _repo_with_evidence(tmp_path)
    manifest = tmp_path / "manifest.md"
    inventory = tmp_path / "inventory.json"
    evidence_root = tmp_path / "evidence"
    _write_discard_manifest(manifest, retained_path=retained_path, privacy=privacy)
    if evidence_overrides is not None:
        _write_discard_evidence(evidence_root, sha, **evidence_overrides)
    else:
        evidence_root.mkdir()
    if expected.endswith("local inventory '.env'"):
        inventory.write_text(inventory_json([]))
    else:
        _discard_inventory(inventory, retained_path)

    assert expected in validate_manifest(
        manifest,
        repo_root=repo,
        inventory_path=inventory,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors


@pytest.mark.parametrize("classification", ["port-as-config/plugin/skill", "port-core-required"])
@pytest.mark.parametrize("private_path", [".env", "state.db", "cache/run.json", "media.png"])
def test_port_classifications_reject_private_artifacts(classification, private_path, tmp_path):
    path = tmp_path / private_path
    path.parent.mkdir(exist_ok=True)
    path.write_text("private\n")
    row = ManifestRow(
        contract_id="port",
        classification=classification,
        callers=["caller"],
        retained_paths=[private_path],
        tests=["test.py"],
        runtime_evidence="runtime",
        privacy="local-only",
        exit_condition="exit",
        upstream_equivalent_search="search" if classification == "port-core-required" else "",
        pristine_failure_test="failure" if classification == "port-core-required" else "",
    )

    assert f"port: private retained path {private_path!r}" in validate_row(row, repo_root=tmp_path).errors


@pytest.mark.parametrize("classification", ["port-as-config/plugin/skill", "port-core-required"])
@pytest.mark.parametrize("example_path", [".env.example", ".envrc"])
def test_port_classifications_reject_env_examples(classification, example_path, tmp_path):
    path = tmp_path / example_path
    path.write_text("example\n")
    row = ManifestRow(
        contract_id="port",
        classification=classification,
        callers=["caller"],
        retained_paths=[example_path],
        tests=["test.py"],
        runtime_evidence="runtime",
        privacy="versionable",
        exit_condition="exit",
        upstream_equivalent_search="search" if classification == "port-core-required" else "",
        pristine_failure_test="failure" if classification == "port-core-required" else "",
    )

    assert f"port: private retained path {example_path!r}" in validate_row(row, repo_root=tmp_path).errors


def test_source_module_named_delivery_ledger_is_not_private(tmp_path):
    path = tmp_path / "gateway" / "delivery_ledger.py"
    path.parent.mkdir()
    path.write_text("# source module\n")

    assert validate_row(
        ManifestRow(
            contract_id="delivery-ledger-source",
            classification="port-as-config/plugin/skill",
            callers=[],
            retained_paths=["gateway/delivery_ledger.py"],
            tests=[],
            runtime_evidence="",
            privacy="versionable",
            exit_condition="",
        ),
        repo_root=tmp_path,
    ).errors == []


def test_manifest_rejects_unknown_classification(tmp_path):
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| slack-media | keep-forever | cron | gateway/delivery.py | tests/gateway/test_delivery.py | rehearsal | local-only | none | | | | | | |\n"
    )

    assert validate_manifest(manifest).errors == [
        "slack-media: unsupported classification 'keep-forever'"
    ]


def test_port_core_required_needs_live_caller_test_and_exit_condition():
    row = ManifestRow(
        contract_id="turn-control",
        classification="port-core-required",
        callers=[],
        retained_paths=["agent/turn_control.py"],
        tests=[],
        runtime_evidence="",
        privacy="versionable",
        exit_condition="",
    )

    assert validate_row(row).errors == [
        "turn-control: port-core-required requires callers, tests, runtime_evidence, and exit_condition"
    ]


def test_manifest_rejects_duplicate_unknown_and_private_artifacts(tmp_path):
    source_path = tmp_path / "gateway" / "delivery_ledger.py"
    source_path.parent.mkdir()
    source_path.write_text("# versionable source module\n")
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| media | discard | | state.db | | | local-only | | | | | | | |\n"
        "| media | upstream-equivalent | | cache/run.json; gateway/delivery_ledger.py | | | versionable | | | | | | | |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path).errors == [
        "media: discard private retained path not in non-deleted local inventory 'state.db'",
        "media: missing discard zero-caller search evidence",
        "media: duplicate contract_id",
        "media: upstream-equivalent requires callers",
        "media: private retained path 'cache/run.json'",
    ]


def test_manifest_rejects_missing_columns_and_missing_versionable_paths(tmp_path):
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| turn | port-core-required | cron | agent/missing.py | tests/missing.py | rehearsal | versionable | search | tests/pristine.py | | | | |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path).errors == [
        "manifest: missing columns: exit_condition"
    ]


def test_manifest_missing_from_disk_is_a_normalized_validation_error(tmp_path):
    assert validate_manifest(tmp_path / "missing.md").errors == [
        "manifest: evidence does not exist"
    ]


def test_core_port_requires_upstream_search_and_pristine_failure_test(tmp_path):
    for relative_path in ("agent/turn_control.py", "tests/turn_control.py"):
        path = tmp_path / relative_path
        path.parent.mkdir(exist_ok=True)
        path.write_text("# evidence\n")
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| turn-control | port-core-required | cron | agent/turn_control.py | tests/turn_control.py | rehearsal | versionable | remove after upstream | | | | | | |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path).errors == [
        "turn-control: port-core-required requires upstream_equivalent_search and pristine_failure_test"
    ]


def test_manifest_inventory_allows_unclaimed_paths_and_same_classification_owners(tmp_path):
    for relative_path in ("agent/a.py", "agent/b.py"):
        path = tmp_path / relative_path
        path.parent.mkdir(exist_ok=True)
        path.write_text("# source\n")
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        inventory_json(
            [
                InventoryRow("agent/a.py", "local", "A", False),
                InventoryRow("agent/b.py", "local", "A", False),
            ]
        )
    )
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| a | discard | | agent/a.py | | | versionable | | | | | | | |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path, inventory_path=inventory).errors == []

    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| a | discard | | agent/a.py; agent/b.py | | | versionable | | | | | | | |\n"
        "| b | discard | | agent/b.py | | | versionable | | | | | | | |\n"
    )
    assert validate_manifest(manifest, repo_root=tmp_path, inventory_path=inventory).errors == []


def test_manifest_rejects_remaining_local_delta_catch_all(tmp_path):
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| remaining-local-delta | port-as-config/plugin/skill | repository dump | | | none | versionable | none | | | | | | |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path).errors == [
        "manifest: synthetic catch-all contract_id 'remaining-local-delta' is not allowed"
    ]


def test_upstream_equivalent_rejects_dummy_repo_evidence(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| equivalent | upstream-equivalent | HEAD:agent/source.py->HEAD:agent/target.py | agent/source.py | tests/target_test.py | runtime/wiring.py | versionable | | dummy | | missing | fake-doc | fake-test | fake-wiring |\n"
    )

    assert validate_manifest(
        manifest,
        repo_root=repo,
        repo=repo,
        evidence_root=tmp_path / "evidence",
        base_sha=sha,
        target_sha=sha,
    ).errors == [
        "equivalent: upstream-equivalent must not set core-only evidence records",
        "equivalent: upstream_code_paths contains invalid repo reference 'missing'",
        "equivalent: upstream_docs_paths contains invalid repo reference 'fake-doc'",
        "equivalent: upstream_tests contains invalid repo reference 'fake-test'",
        "equivalent: runtime_wiring_paths contains invalid repo reference 'fake-wiring'",
    ]


def test_core_port_rejects_missing_or_malformed_evidence_records(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    (evidence_root / "upstream.json").write_text("{}")
    (evidence_root / "pristine.json").write_text("{}")
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| core | port-core-required | HEAD:agent/source.py->HEAD:agent/target.py | agent/target.py | tests/target_test.py | runtime/wiring.py | versionable | remove | evidence://upstream.json | evidence://pristine.json | | | | |\n"
    )

    assert validate_manifest(
        manifest,
        repo_root=repo,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors == [
        "core: malformed upstream-equivalent search evidence 'evidence://upstream.json'",
        "core: malformed pristine failure evidence 'evidence://pristine.json'",
    ]


def test_core_port_rejects_evidence_with_an_unsearched_ref(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    (evidence_root / "upstream.json").write_text(
        json.dumps(
            {
                "kind": "upstream-equivalent-search",
                "base_sha": sha,
                "target_sha": sha,
                "query": "turn control",
                "searched_refs": ["missing-ref"],
                "results": [{"ref": "HEAD", "path": "agent/target.py"}],
            }
        )
    )
    (evidence_root / "pristine.json").write_text(
        json.dumps(
            {
                "kind": "pristine-failure",
                "base_sha": sha,
                "target_sha": sha,
                "test_path": "tests/pristine_test.py",
                "nodeid": "tests/pristine_test.py::test_contract",
                "fingerprint": "sha256:abc",
                "outcome": "failed",
            }
        )
    )
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| core | port-core-required | HEAD:agent/source.py->HEAD:agent/target.py | agent/target.py | tests/target_test.py | runtime/wiring.py | versionable | remove | evidence://upstream.json | evidence://pristine.json | | | | |\n"
    )

    assert validate_manifest(
        manifest,
        repo_root=repo,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors == ["core: upstream search evidence has invalid searched ref 'missing-ref'"]


def test_core_port_rejects_evidence_result_for_another_path(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    (evidence_root / "upstream.json").write_text(
        json.dumps(
            {
                "kind": "upstream-equivalent-search",
                "base_sha": sha,
                "target_sha": sha,
                "query": "turn control",
                "searched_refs": ["HEAD"],
                "results": [{"ref": "HEAD", "path": "docs/target.md"}],
            }
        )
    )
    (evidence_root / "pristine.json").write_text(
        json.dumps(
            {
                "kind": "pristine-failure",
                "base_sha": sha,
                "target_sha": sha,
                "test_path": "tests/pristine_test.py",
                "nodeid": "tests/pristine_test.py::test_contract",
                "fingerprint": "sha256:abc",
                "outcome": "failed",
            }
        )
    )
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| core | port-core-required | HEAD:agent/source.py->HEAD:agent/target.py | agent/target.py | tests/target_test.py | runtime/wiring.py | versionable | remove | evidence://upstream.json | evidence://pristine.json | | | | |\n"
    )

    assert validate_manifest(
        manifest,
        repo_root=repo,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors == ["core: upstream search result path does not match retained paths"]


def test_core_port_rejects_searched_ref_not_resolving_target_sha(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-b", "local-result"],
        check=True,
        capture_output=True,
        text=True,
    )
    (repo / "agent" / "target.py").write_text("# local result\n")
    subprocess.run(["git", "-C", str(repo), "add", "agent/target.py"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "local result"],
        check=True,
        capture_output=True,
        text=True,
    )
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    (evidence_root / "upstream.json").write_text(
        json.dumps(
            {
                "kind": "upstream-equivalent-search",
                "base_sha": sha,
                "target_sha": sha,
                "query": "turn control",
                "searched_refs": ["local-result"],
                "results": [{"ref": "local-result", "path": "agent/target.py"}],
            }
        )
    )
    (evidence_root / "pristine.json").write_text(
        json.dumps(
            {
                "kind": "pristine-failure",
                "base_sha": sha,
                "target_sha": sha,
                "test_path": "tests/pristine_test.py",
                "nodeid": "tests/pristine_test.py::test_contract",
                "fingerprint": "sha256:abc",
                "outcome": "failed",
            }
        )
    )
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| core | port-core-required | local-result:agent/source.py->local-result:agent/target.py | agent/target.py | tests/target_test.py | runtime/wiring.py | versionable | remove | evidence://upstream.json | evidence://pristine.json | | | | |\n"
    )

    assert validate_manifest(
        manifest,
        repo_root=repo,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors == [
        "core: upstream search evidence ref 'local-result' does not resolve target_sha"
    ]


def test_inventory_uses_merge_base_sorts_paths_and_has_stable_json():
    commands = []

    def run(command):
        commands.append(command)
        if command[:2] == ["git", "merge-base"]:
            return "base-sha\n"
        if command[-1] == "base-sha..local/main":
            return "M\tz.py\nA\ta.py\n"
        return "D\ta.py\nM\tb.py\n"

    rows = collect_inventory(
        local_ref="local/main", upstream_ref="v2026.8.3", run=run
    )

    assert [(row.path, row.side, row.status, row.overlap) for row in rows] == [
        ("a.py", "local", "A", True),
        ("a.py", "upstream", "D", True),
        ("b.py", "upstream", "M", False),
        ("z.py", "local", "M", False),
    ]
    assert commands == [
        ["git", "merge-base", "local/main", "v2026.8.3"],
        ["git", "diff", "--name-status", "base-sha..local/main"],
        ["git", "diff", "--name-status", "base-sha..v2026.8.3"],
    ]
    assert inventory_json(rows) == inventory_json(rows)
    assert json.loads(inventory_json(rows))[0]["path"] == "a.py"


def _write_conflict_inputs(tmp_path, *, inventory_rows, manifest_paths, ledger_rows):
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps(inventory_rows))
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        f"| contract | discard | search | {'; '.join(manifest_paths)} | | | versionable | | | | | | | |\n"
    )
    ledger = tmp_path / "ledger.md"
    ledger.write_text(
        "| path | upstream_base | local_contract | decision | target_path | focused_tests | exit_condition |\n"
        "|---|---|---|---|---|---|---|\n"
        + "".join(_conflict_ledger_line(row) for row in ledger_rows)
    )
    return inventory, manifest, ledger


def _conflict_ledger_line(row):
    if len(row) == 3:
        path, decision, target = row
        local_contract = "contract"
    else:
        path, local_contract, decision, target = row
    return (
        f"| {path} | v2026.8.3 | {local_contract} | {decision} | {target} | focused | exit |\n"
    )


def _write_owned_conflict_inputs(tmp_path, *, inventory_rows, manifest_rows, ledger_rows):
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps(inventory_rows))
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        + "".join(
            f"| {contract_id} | {classification} | search | {'; '.join(paths)} | | proof | versionable | exit | | | | | | |\n"
            for contract_id, classification, paths in manifest_rows
        )
    )
    ledger = tmp_path / "ledger.md"
    ledger.write_text(
        "| path | upstream_base | local_contract | decision | target_path | focused_tests | exit_condition |\n"
        "|---|---|---|---|---|---|---|\n"
        + "".join(_conflict_ledger_line(row) for row in ledger_rows)
    )
    return inventory, manifest, ledger


def _run_manifest_cli(inventory, manifest, context):
    return subprocess.run(
        [
            sys.executable,
            "scripts/hermes_upgrade_inventory.py",
            "validate-manifest",
            str(manifest),
            "--inventory",
            str(inventory),
            "--repo",
            str(context["repo"]),
            "--evidence-root",
            str(context["evidence_root"]),
            "--base-sha",
            context["base_sha"],
            "--target-sha",
            context["target_sha"],
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def _run_conflict_cli(inventory, manifest, ledger, context):
    return subprocess.run(
        [
            sys.executable,
            "scripts/hermes_upgrade_inventory.py",
            "validate-conflicts",
            "--inventory",
            str(inventory),
            "--manifest",
            str(manifest),
            "--ledger",
            str(ledger),
            "--repo",
            str(context["repo"]),
            "--evidence-root",
            str(context["evidence_root"]),
            "--base-sha",
            context["base_sha"],
            "--target-sha",
            context["target_sha"],
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_manifest_api_and_cli(inventory, manifest, context, expected_errors):
    assert validate_manifest(
        manifest,
        repo_root=context["repo"],
        inventory_path=inventory,
        **context,
    ).errors == expected_errors

    completed = _run_manifest_cli(inventory, manifest, context)
    assert completed.returncode == int(bool(expected_errors))
    assert completed.stdout == "".join(f"{error}\n" for error in expected_errors)
    assert completed.stderr == ""


def _assert_conflict_api_and_cli(inventory, manifest, ledger, context, expected_errors):
    assert validate_conflicts(inventory, manifest, ledger, **context).errors == expected_errors

    completed = _run_conflict_cli(inventory, manifest, ledger, context)
    assert completed.returncode == int(bool(expected_errors))
    assert completed.stdout == "".join(f"{error}\n" for error in expected_errors)
    assert completed.stderr == ""


def _conflict_context(tmp_path, *, extra_paths=()):
    repo, sha = _repo_with_evidence(
        tmp_path,
        extra_paths=(
            "agent/a.py",
            "agent/b.py",
            "agent/kept.py",
            "agent/untracked.py",
        )
        + tuple(extra_paths),
    )
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    return {
        "repo": repo,
        "evidence_root": evidence_root,
        "base_sha": sha,
        "target_sha": sha,
    }


def _write_upstream_equivalent_conflict_manifest(path, retained_path):
    path.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        f"| equivalent | upstream-equivalent | HEAD:agent/source.py->HEAD:agent/target.py | {retained_path} | tests/target_test.py | runtime/wiring.py | versionable | upstream owns the behavior | | | HEAD:agent/target.py | HEAD:docs/target.md | HEAD:tests/target_test.py | HEAD:runtime/wiring.py |\n"
    )


def _local_only_shared_owner_inputs(tmp_path, classifications):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/a.py", "side": "local", "status": "A", "overlap": False}
        ],
        manifest_rows=[
            ("owner-a", classifications[0], ["agent/a.py"]),
            ("owner-b", classifications[1], ["agent/a.py"]),
        ],
        ledger_rows=[
            (
                "agent/codex_runtime.py",
                "required-audit",
                "upstream-equivalent",
                "agent/codex_runtime.py",
            )
        ],
    )
    context = _conflict_context(tmp_path, extra_paths=("agent/codex_runtime.py",))
    return inventory, manifest, ledger, context


def test_validate_manifest_api_rejects_local_only_conflicting_owner_classifications(tmp_path):
    inventory, manifest, _, context = _local_only_shared_owner_inputs(
        tmp_path,
        ("discard", "port-as-config/plugin/skill"),
    )

    assert validate_manifest(
        manifest,
        repo_root=context["repo"],
        inventory_path=inventory,
        **context,
    ).errors == [
        "manifest: ambiguous classifications for retained path 'agent/a.py': 'discard', 'port-as-config/plugin/skill'"
    ]


def test_validate_manifest_cli_rejects_local_only_conflicting_owner_classifications(tmp_path):
    inventory, manifest, _, context = _local_only_shared_owner_inputs(
        tmp_path,
        ("discard", "port-as-config/plugin/skill"),
    )

    completed = _run_manifest_cli(inventory, manifest, context)
    assert completed.returncode == 1
    assert completed.stdout == (
        "manifest: ambiguous classifications for retained path 'agent/a.py': "
        "'discard', 'port-as-config/plugin/skill'\n"
    )
    assert completed.stderr == ""


def test_validate_conflicts_api_reuses_local_only_manifest_classification_ambiguity(tmp_path):
    inventory, manifest, ledger, context = _local_only_shared_owner_inputs(
        tmp_path,
        ("discard", "port-as-config/plugin/skill"),
    )

    assert validate_conflicts(inventory, manifest, ledger, **context).errors == [
        "manifest: ambiguous classifications for retained path 'agent/a.py': 'discard', 'port-as-config/plugin/skill'"
    ]


def test_validate_conflicts_cli_reuses_local_only_manifest_classification_ambiguity(tmp_path):
    inventory, manifest, ledger, context = _local_only_shared_owner_inputs(
        tmp_path,
        ("discard", "port-as-config/plugin/skill"),
    )

    completed = _run_conflict_cli(inventory, manifest, ledger, context)
    assert completed.returncode == 1
    assert completed.stdout == (
        "manifest: ambiguous classifications for retained path 'agent/a.py': "
        "'discard', 'port-as-config/plugin/skill'\n"
    )
    assert completed.stderr == ""


def test_local_only_same_classification_multi_owner_passes_manifest_and_conflicts_api_and_cli(
    tmp_path,
):
    inventory, manifest, ledger, context = _local_only_shared_owner_inputs(
        tmp_path,
        ("discard", "discard"),
    )

    _assert_manifest_api_and_cli(inventory, manifest, context, [])
    _assert_conflict_api_and_cli(inventory, manifest, ledger, context, [])


def test_validate_conflicts_ignores_ordinary_overlap_without_a_manifest_contract(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
            {"path": "agent/deleted.py", "side": "local", "status": "D", "overlap": True},
            {"path": "agent/deleted.py", "side": "upstream", "status": "M", "overlap": True},
            {"path": "agent/b.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/b.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=["agent/kept.py"],
        ledger_rows=[("agent/kept.py", "discard", "agent/kept.py")],
    )

    assert validate_conflicts(inventory, manifest, ledger, **_conflict_context(tmp_path)).errors == []


def test_validate_conflicts_requires_each_manifest_referenced_overlap_once(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/a.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/a.py", "side": "upstream", "status": "M", "overlap": True},
            {"path": "agent/b.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/b.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=["agent/a.py", "agent/b.py"],
        ledger_rows=[("agent/a.py", "discard", "agent/a.py")],
    )

    assert validate_conflicts(inventory, manifest, ledger, **_conflict_context(tmp_path)).errors == [
        "conflicts: manifest overlap path missing from ledger 'agent/b.py'"
    ]


def test_validate_conflicts_api_and_cli_reject_false_manifest_owner(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_rows=[("actual-owner", "discard", ["agent/kept.py"])],
        ledger_rows=[("agent/kept.py", "false-owner", "discard", "agent/kept.py")],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path),
        [
            "conflicts: local_contract mismatch for 'agent/kept.py': expected 'actual-owner', got 'false-owner'"
        ],
    )


def test_validate_conflicts_api_and_cli_reject_manifest_decision_mismatch(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_rows=[("actual-owner", "discard", ["agent/kept.py"])],
        ledger_rows=[
            (
                "agent/kept.py",
                "actual-owner",
                "port-as-config/plugin/skill",
                "agent/kept.py",
            )
        ],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path),
        [
            "conflicts: decision mismatch for 'agent/kept.py': expected 'discard', got 'port-as-config/plugin/skill'"
        ],
    )


def test_validate_conflicts_api_and_cli_accept_valid_manifest_owner_and_decision(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_rows=[("actual-owner", "discard", ["agent/kept.py"])],
        ledger_rows=[("agent/kept.py", "actual-owner", "discard", "agent/kept.py")],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path),
        [],
    )


def test_validate_conflicts_api_and_cli_accept_canonical_same_classification_owner_set(
    tmp_path,
):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_rows=[
            ("owner-z", "discard", ["agent/kept.py"]),
            ("owner-a", "discard", ["agent/kept.py"]),
        ],
        ledger_rows=[("agent/kept.py", "owner-a;owner-z", "discard", "agent/kept.py")],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path),
        [],
    )


def test_validate_conflicts_api_and_cli_reject_noncanonical_owner_order(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_rows=[
            ("owner-z", "discard", ["agent/kept.py"]),
            ("owner-a", "discard", ["agent/kept.py"]),
        ],
        ledger_rows=[("agent/kept.py", "owner-z;owner-a", "discard", "agent/kept.py")],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path),
        [
            "conflicts: local_contract mismatch for 'agent/kept.py': expected 'owner-a;owner-z', got 'owner-z;owner-a'"
        ],
    )


def test_validate_conflicts_api_and_cli_reject_ambiguous_owner_classifications(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_rows=[
            ("discard-owner", "discard", ["agent/kept.py"]),
            ("port-owner", "port-as-config/plugin/skill", ["agent/kept.py"]),
        ],
        ledger_rows=[
            ("agent/kept.py", "discard-owner;port-owner", "discard", "agent/kept.py")
        ],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path),
        [
            "manifest: ambiguous classifications for retained path 'agent/kept.py': 'discard', 'port-as-config/plugin/skill'"
        ],
    )


def test_validate_conflicts_api_and_cli_accept_fixed_unowned_required_audit_marker(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_rows=[("unrelated", "discard", [])],
        ledger_rows=[
            (
                "agent/codex_runtime.py",
                "required-audit",
                "upstream-equivalent",
                "agent/codex_runtime.py",
            )
        ],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path, extra_paths=("agent/codex_runtime.py",)),
        [],
    )


def test_validate_conflicts_api_and_cli_reject_arbitrary_fixed_audit_owner(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_rows=[("unrelated", "discard", [])],
        ledger_rows=[
            (
                "agent/codex_runtime.py",
                "fabricated-contract",
                "upstream-equivalent",
                "agent/codex_runtime.py",
            )
        ],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path, extra_paths=("agent/codex_runtime.py",)),
        [
            "conflicts: local_contract mismatch for required audit path 'agent/codex_runtime.py': expected 'required-audit', got 'fabricated-contract'"
        ],
    )


def test_validate_conflicts_api_and_cli_reject_fixed_audit_decision_mismatch(tmp_path):
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_rows=[("unrelated", "discard", [])],
        ledger_rows=[
            (
                "agent/codex_runtime.py",
                "required-audit",
                "discard",
                "agent/codex_runtime.py",
            )
        ],
    )

    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        _conflict_context(tmp_path, extra_paths=("agent/codex_runtime.py",)),
        [
            "conflicts: decision mismatch for required audit path 'agent/codex_runtime.py': expected 'upstream-equivalent', got 'discard'"
        ],
    )


def test_validate_conflicts_requires_target_present_audit_paths_including_target_only(tmp_path):
    base_paths = REQUIRED_AUDIT_PATHS - {"hermes_cli/config_migrations.py"}
    repo, base_sha = _repo_with_evidence(tmp_path, extra_paths=tuple(sorted(base_paths)))
    target_only = repo / "hermes_cli" / "config_migrations.py"
    target_only.parent.mkdir(exist_ok=True)
    target_only.write_text("# target-only audit path\n")
    subprocess.run(
        ["git", "-C", str(repo), "add", "hermes_cli/config_migrations.py"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "target-only audit path"],
        check=True,
        capture_output=True,
        text=True,
    )
    target_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    inventory, manifest, ledger = _write_owned_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_rows=[("unrelated", "discard", [])],
        ledger_rows=[
            (path, "required-audit", "upstream-equivalent", path)
            for path in sorted(base_paths)
        ],
    )
    context = {
        "repo": repo,
        "evidence_root": tmp_path / "evidence",
        "base_sha": base_sha,
        "target_sha": target_sha,
    }
    context["evidence_root"].mkdir()

    assert validate_conflicts(inventory, manifest, ledger, **context).errors == [
        "conflicts: required audit path missing from ledger 'hermes_cli/config_migrations.py'"
    ]

    ledger.write_text(
        ledger.read_text()
        + "| hermes_cli/config_migrations.py | target-only | required-audit | upstream-equivalent | hermes_cli/config_migrations.py | scripts/run_tests.sh tests/hermes_cli/test_config.py -q | remove after Task 11 copied-home migration proof |\n"
    )
    _assert_conflict_api_and_cli(
        inventory,
        manifest,
        ledger,
        context,
        [
            "conflicts: local_contract mismatch for required audit path 'hermes_cli/config_migrations.py': expected 'target-provided-required-audit', got 'required-audit'"
        ],
    )

    ledger.write_text(
        ledger.read_text().replace(
            "| target-only | required-audit | upstream-equivalent |",
            "| target-only | target-provided-required-audit | upstream-equivalent |",
        )
    )
    _assert_conflict_api_and_cli(inventory, manifest, ledger, context, [])


def test_validate_conflicts_requires_complete_manifest_validation_context(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_paths=[],
        ledger_rows=[("agent/untracked.py", "discard", "agent/untracked.py")],
    )

    assert validate_conflicts(inventory, manifest, ledger).errors == [
        "conflicts: missing repo context",
        "conflicts: missing evidence_root context",
        "conflicts: missing base_sha context",
        "conflicts: missing target_sha context",
    ]


def test_validate_conflicts_uses_context_shas_for_required_non_overlap_audit_paths(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path, extra_paths=("agent/memory_provider.py",))
    (repo / "agent" / "memory_provider.py").unlink()
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "remove audit path"],
        check=True,
        capture_output=True,
        text=True,
    )
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_paths=[],
        ledger_rows=[
            (
                "agent/memory_provider.py",
                "required-audit",
                "upstream-equivalent",
                "agent/memory_provider.py",
            )
        ],
    )

    assert validate_conflicts(
        inventory,
        manifest,
        ledger,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors == []


def test_validate_conflicts_rejects_duplicate_and_unsupported_rows(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/a.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/a.py", "side": "upstream", "status": "M", "overlap": True},
            {"path": "agent/b.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/b.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=["agent/a.py"],
        ledger_rows=[
            ("agent/a.py", "not-a-decision", "agent/a.py"),
            ("agent/a.py", "discard", "agent/a.py"),
        ],
    )

    assert validate_conflicts(inventory, manifest, ledger, **_conflict_context(tmp_path)).errors == [
        "conflicts: duplicate ledger path 'agent/a.py'",
        "conflicts: unsupported decision for 'agent/a.py': 'not-a-decision'",
    ]


def test_validate_conflicts_rejects_a_malformed_ledger_row(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_paths=[],
        ledger_rows=[("agent/untracked.py", "discard", "agent/untracked.py")],
    )
    ledger.write_text(ledger.read_text() + "| agent/malformed.py | v2026.8.3 |\n")

    assert validate_conflicts(inventory, manifest, ledger, **_conflict_context(tmp_path)).errors == [
        "ledger: malformed row"
    ]


def test_validate_conflicts_rejects_duplicate_ledger_headers(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_paths=[],
        ledger_rows=[("agent/untracked.py", "discard", "agent/untracked.py")],
    )
    ledger.write_text(
        ledger.read_text().replace(
            "| path | upstream_base |", "| path | path | upstream_base |", 1
        )
    )

    assert validate_conflicts(inventory, manifest, ledger, **_conflict_context(tmp_path)).errors == [
        "ledger: duplicate column header 'path'"
    ]


def test_validate_conflicts_cli_rejects_malformed_and_duplicate_manifest_rows(tmp_path):
    context = _conflict_context(tmp_path)
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/kept.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/kept.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=["agent/kept.py"],
        ledger_rows=[("agent/kept.py", "discard", "agent/kept.py")],
    )
    command = [
        sys.executable,
        "scripts/hermes_upgrade_inventory.py",
        "validate-conflicts",
        "--inventory",
        str(inventory),
        "--manifest",
        str(manifest),
        "--ledger",
        str(ledger),
        "--repo",
        str(context["repo"]),
        "--evidence-root",
        str(context["evidence_root"]),
        "--base-sha",
        context["base_sha"],
        "--target-sha",
        context["target_sha"],
    ]

    manifest.write_text(manifest.read_text() + "| malformed | discard |\n")
    malformed = subprocess.run(command, capture_output=True, text=True, check=False)
    assert malformed.returncode == 1
    assert malformed.stdout == "manifest: malformed row\n"
    assert malformed.stderr == ""

    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition | upstream_equivalent_search | pristine_failure_test | upstream_code_paths | upstream_docs_paths | upstream_tests | runtime_wiring_paths |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| contract | discard | search | agent/kept.py | | | versionable | | | | | | | |\n"
        "| contract | discard | search | agent/kept.py | | | versionable | | | | | | | |\n"
    )
    duplicate = subprocess.run(command, capture_output=True, text=True, check=False)
    assert duplicate.returncode == 1
    assert duplicate.stdout == (
        "contract: duplicate contract_id\n"
        "manifest: local inventory path classified more than once 'agent/kept.py'\n"
        "conflicts: overlap path claimed more than once in manifest 'agent/kept.py'\n"
    )
    assert duplicate.stderr == ""


def test_validate_conflicts_reuses_manifest_row_validation(tmp_path):
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[],
        manifest_paths=[],
        ledger_rows=[("agent/untracked.py", "discard", "agent/untracked.py")],
    )
    manifest.write_text(manifest.read_text().replace("| contract | discard |", "| contract | unknown |"))

    assert validate_conflicts(inventory, manifest, ledger, **_conflict_context(tmp_path)).errors == [
        "contract: unsupported classification 'unknown'",
        "conflicts: unexpected ledger path 'agent/untracked.py'",
    ]


def test_validate_conflicts_cli_is_silent_for_a_complete_required_overlap(tmp_path):
    context = _conflict_context(tmp_path, extra_paths=("agent/codex_runtime.py",))
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": "agent/codex_runtime.py", "side": "local", "status": "M", "overlap": True},
            {"path": "agent/codex_runtime.py", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=["agent/codex_runtime.py"],
        ledger_rows=[
            ("agent/codex_runtime.py", "discard", "agent/codex_runtime.py")
        ],
    )

    completed = subprocess.run(
        [
            sys.executable,
            "scripts/hermes_upgrade_inventory.py",
            "validate-conflicts",
            "--inventory",
            str(inventory),
            "--manifest",
            str(manifest),
            "--ledger",
            str(ledger),
            "--repo",
            str(context["repo"]),
            "--evidence-root",
            str(context["evidence_root"]),
            "--base-sha",
            context["base_sha"],
            "--target-sha",
            context["target_sha"],
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_validate_conflicts_uses_complete_context_for_target_tracked_private_upstream_equivalent(
    tmp_path,
):
    repo, sha = _repo_with_evidence(tmp_path, extra_paths=(".env.example",))
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": ".env.example", "side": "local", "status": "M", "overlap": True},
            {"path": ".env.example", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=[],
        ledger_rows=[
            (".env.example", "equivalent", "upstream-equivalent", ".env.example")
        ],
    )
    _write_upstream_equivalent_conflict_manifest(manifest, ".env.example")

    context = {
        "repo": repo,
        "evidence_root": evidence_root,
        "base_sha": sha,
        "target_sha": sha,
    }
    assert validate_manifest(
        manifest,
        repo_root=repo,
        inventory_path=inventory,
        **context,
    ).errors == []
    assert validate_conflicts(inventory, manifest, ledger, **context).errors == []

    completed = subprocess.run(
        [
            sys.executable,
            "scripts/hermes_upgrade_inventory.py",
            "validate-conflicts",
            "--inventory",
            str(inventory),
            "--manifest",
            str(manifest),
            "--ledger",
            str(ledger),
            "--repo",
            str(repo),
            "--evidence-root",
            str(evidence_root),
            "--base-sha",
            sha,
            "--target-sha",
            sha,
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_validate_conflicts_rejects_private_upstream_equivalent_not_tracked_at_target(tmp_path):
    repo, sha = _repo_with_evidence(tmp_path)
    forged = repo / ".envrc"
    forged.write_text("not committed\n")
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    inventory, manifest, ledger = _write_conflict_inputs(
        tmp_path,
        inventory_rows=[
            {"path": ".envrc", "side": "local", "status": "M", "overlap": True},
            {"path": ".envrc", "side": "upstream", "status": "M", "overlap": True},
        ],
        manifest_paths=[],
        ledger_rows=[(".envrc", "equivalent", "upstream-equivalent", ".envrc")],
    )
    _write_upstream_equivalent_conflict_manifest(manifest, ".envrc")

    assert validate_conflicts(
        inventory,
        manifest,
        ledger,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=sha,
        target_sha=sha,
    ).errors == [
        "equivalent: upstream-equivalent private retained path is not tracked at target '.envrc'"
    ]

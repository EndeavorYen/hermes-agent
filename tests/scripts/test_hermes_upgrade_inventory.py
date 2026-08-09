import json

from scripts.hermes_upgrade_inventory import (
    ManifestRow,
    collect_inventory,
    inventory_json,
    validate_manifest,
    validate_row,
)


def test_manifest_rejects_unknown_classification(tmp_path):
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| slack-media | keep-forever | cron | gateway/delivery.py | tests/gateway/test_delivery.py | rehearsal | local-only | none |\n"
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
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy | exit_condition |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| media | discard | | state.db | | | local-only | |\n"
        "| media | upstream-equivalent | | cache/run.json; gateway/delivery_ledger.py | | | versionable | |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path).errors == [
        "media: private retained path 'state.db'",
        "media: duplicate contract_id",
        "media: upstream-equivalent requires callers",
        "media: private retained path 'cache/run.json'",
    ]


def test_manifest_rejects_missing_columns_and_missing_versionable_paths(tmp_path):
    manifest = tmp_path / "manifest.md"
    manifest.write_text(
        "| contract_id | classification | callers | retained_paths | tests | runtime_evidence | privacy |\n"
        "|---|---|---|---|---|---|---|\n"
        "| turn | port-core-required | cron | agent/missing.py | tests/missing.py | rehearsal | versionable |\n"
    )

    assert validate_manifest(manifest, repo_root=tmp_path).errors == [
        "manifest: missing columns: exit_condition"
    ]


def test_manifest_missing_from_disk_is_a_normalized_validation_error(tmp_path):
    assert validate_manifest(tmp_path / "missing.md").errors == [
        "manifest: evidence does not exist"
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

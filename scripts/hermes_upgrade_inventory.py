"""Deterministic inventory and contract validation for Hermes upgrades."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Sequence


CLASSIFICATIONS = {
    "discard",
    "upstream-equivalent",
    "port-as-config/plugin/skill",
    "port-core-required",
    "upstream-pr-candidate",
}
MANIFEST_COLUMNS = (
    "contract_id",
    "classification",
    "callers",
    "retained_paths",
    "tests",
    "runtime_evidence",
    "privacy",
    "exit_condition",
    "upstream_equivalent_search",
    "pristine_failure_test",
    "upstream_code_paths",
    "upstream_docs_paths",
    "upstream_tests",
    "runtime_wiring_paths",
)
CONFLICT_LEDGER_COLUMNS = (
    "path",
    "upstream_base",
    "local_contract",
    "decision",
    "target_path",
    "focused_tests",
    "exit_condition",
)
TASK5_REQUIRED_CONFLICT_PATHS = {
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
MEDIA_EXTENSIONS = {
    ".avi",
    ".gif",
    ".jpeg",
    ".jpg",
    ".m4a",
    ".mkv",
    ".mov",
    ".mp3",
    ".mp4",
    ".ogg",
    ".png",
    ".wav",
    ".webm",
    ".webp",
}


@dataclass(frozen=True)
class InventoryRow:
    path: str
    side: str
    status: str
    overlap: bool


@dataclass(frozen=True)
class ManifestRow:
    contract_id: str
    classification: str
    callers: list[str]
    retained_paths: list[str]
    tests: list[str]
    runtime_evidence: str
    privacy: str
    exit_condition: str
    upstream_equivalent_search: str = ""
    pristine_failure_test: str = ""
    upstream_code_paths: list[str] = field(default_factory=list)
    upstream_docs_paths: list[str] = field(default_factory=list)
    upstream_tests: list[str] = field(default_factory=list)
    runtime_wiring_paths: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ValidationResult:
    errors: list[str]


def _split_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_separator(cells: Sequence[str]) -> bool:
    return all(cell and set(cell) <= {"-", ":"} for cell in cells)


def _split_values(value: str) -> list[str]:
    return [item.strip() for item in value.split(";") if item.strip()]


def parse_markdown_table(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Return the first Markdown table from *path* as literal cell values."""
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("|")
    ]
    if len(lines) < 2:
        return [], []
    headers = _split_cells(lines[0])
    if not _is_separator(_split_cells(lines[1])):
        return [], []
    rows: list[dict[str, str]] = []
    for line in lines[2:]:
        cells = _split_cells(line)
        if len(cells) != len(headers) or _is_separator(cells):
            continue
        rows.append(dict(zip(headers, cells, strict=True)))
    return headers, rows


def _private_path(path: str) -> bool:
    candidate = Path(path)
    parts = candidate.parts
    name = candidate.name.lower()
    if name == "state.db" or any(part.lower() == "cache" for part in parts):
        return True
    if any(part.startswith(".env") for part in parts):
        return True
    if name == "ledger" or "ledger" in {part.lower() for part in parts[:-1]}:
        return True
    if "ledger" in name and candidate.suffix.lower() in {".json", ".jsonl", ".db"}:
        return True
    return candidate.suffix.lower() in MEDIA_EXTENSIONS


def _git_has_path(repo: Path, reference: str) -> bool:
    completed = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", reference],
        capture_output=True,
        text=True, encoding="utf-8",
        check=False,
    )
    return completed.returncode == 0


def _git_has_blob(repo: Path, reference: str) -> bool:
    completed = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-t", reference],
        capture_output=True,
        text=True, encoding="utf-8",
        check=False,
    )
    return completed.returncode == 0 and completed.stdout.strip() == "blob"


def _allows_private_retained_path(
    row: ManifestRow, path: str, repo: Path | None, target_sha: str | None
) -> bool:
    if row.classification == "discard":
        return True
    return bool(
        row.classification == "upstream-equivalent"
        and repo is not None
        and target_sha is not None
        and _git_has_blob(repo, f"{target_sha}:{path}")
    )


def _is_repo_reference(repo: Path, value: str) -> bool:
    ref, separator, path = value.partition(":")
    return bool(separator and ref and path and _git_has_path(repo, f"{ref}:{path}"))


def _git_has_ref(repo: Path, reference: str) -> bool:
    return _git_resolve_ref(repo, reference) is not None


def _git_resolve_ref(repo: Path, reference: str) -> str | None:
    completed = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{reference}^{{commit}}"],
        capture_output=True,
        text=True, encoding="utf-8",
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


def _validate_repo_references(
    contract_id: str, label: str, references: list[str], repo: Path
) -> list[str]:
    return [
        f"{contract_id}: {label} contains invalid repo reference {reference!r}"
        for reference in references
        if not _is_repo_reference(repo, reference)
    ]


def _validate_caller_mappings(contract_id: str, callers: list[str], repo: Path) -> list[str]:
    errors: list[str] = []
    for caller in callers:
        source, separator, target = caller.partition("->")
        if not separator or not _is_repo_reference(repo, source) or not _is_repo_reference(repo, target):
            errors.append(f"{contract_id}: invalid caller migration mapping {caller!r}")
    return errors


def _resolve_evidence(identifier: str, evidence_root: Path) -> dict[str, object] | None:
    if not identifier.startswith("evidence://"):
        return None
    relative_path = identifier.removeprefix("evidence://")
    candidate = (evidence_root / relative_path).resolve()
    if evidence_root.resolve() not in candidate.parents or not candidate.is_file():
        return None
    try:
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _valid_sha_pair(payload: dict[str, object], base_sha: str, target_sha: str) -> bool:
    return payload.get("base_sha") == base_sha and payload.get("target_sha") == target_sha


def _validate_core_evidence(
    row: ManifestRow, repo: Path, evidence_root: Path, base_sha: str, target_sha: str
) -> list[str]:
    errors: list[str] = []
    upstream = _resolve_evidence(row.upstream_equivalent_search, evidence_root)
    if not upstream or not all(
        [
            upstream.get("kind") == "upstream-equivalent-search",
            _valid_sha_pair(upstream, base_sha, target_sha),
            isinstance(upstream.get("query"), str) and bool(upstream["query"]),
            isinstance(upstream.get("searched_refs"), list) and bool(upstream["searched_refs"]),
            isinstance(upstream.get("results"), list) and bool(upstream["results"]),
        ]
    ):
        errors.append(
            f"{row.contract_id}: malformed upstream-equivalent search evidence {row.upstream_equivalent_search!r}"
        )
    else:
        searched_refs = upstream["searched_refs"]
        searched_refs_valid = True
        for searched_ref in searched_refs:
            resolved_ref = _git_resolve_ref(repo, searched_ref) if isinstance(searched_ref, str) else None
            if resolved_ref is None:
                errors.append(
                    f"{row.contract_id}: upstream search evidence has invalid searched ref {searched_ref!r}"
                )
                searched_refs_valid = False
                break
            if resolved_ref != target_sha:
                errors.append(
                    f"{row.contract_id}: upstream search evidence ref {searched_ref!r} does not resolve target_sha"
                )
                searched_refs_valid = False
                break
        result_paths: list[str] = []
        for result in upstream["results"] if searched_refs_valid else []:
            if not isinstance(result, dict) or not isinstance(result.get("ref"), str) or not isinstance(result.get("path"), str):
                errors.append(
                    f"{row.contract_id}: malformed upstream-equivalent search evidence {row.upstream_equivalent_search!r}"
                )
                break
            if result["ref"] not in searched_refs:
                errors.append(
                    f"{row.contract_id}: upstream search result ref {result['ref']!r} is not in searched_refs"
                )
                break
            if not _is_repo_reference(repo, f"{result['ref']}:{result['path']}"):
                errors.append(
                    f"{row.contract_id}: upstream search result has invalid repo path {result['path']!r}"
                )
                break
            result_paths.append(result["path"])
        if result_paths and not set(result_paths).intersection(row.retained_paths):
            errors.append(f"{row.contract_id}: upstream search result path does not match retained paths")
    pristine = _resolve_evidence(row.pristine_failure_test, evidence_root)
    if not pristine or not all(
        [
            pristine.get("kind") == "pristine-failure",
            _valid_sha_pair(pristine, base_sha, target_sha),
            isinstance(pristine.get("test_path"), str),
            isinstance(pristine.get("nodeid"), str),
            isinstance(pristine.get("fingerprint"), str) and bool(pristine["fingerprint"]),
            pristine.get("outcome") == "failed",
        ]
    ):
        errors.append(f"{row.contract_id}: malformed pristine failure evidence {row.pristine_failure_test!r}")
    elif not _git_has_path(repo, f"{base_sha}:{pristine['test_path']}") or not pristine[
        "nodeid"
    ].startswith(f"{pristine['test_path']}::"):
        errors.append(f"{row.contract_id}: pristine failure evidence has mismatched test path")
    return errors


def _validate_discard_private_paths(
    row: ManifestRow,
    private_paths: list[str],
    local_inventory_paths: set[str] | None,
    repo: Path | None,
    evidence_root: Path | None,
    base_sha: str | None,
    target_sha: str | None,
) -> list[str]:
    errors: list[str] = []
    for retained_path in private_paths:
        if local_inventory_paths is None or retained_path not in local_inventory_paths:
            errors.append(
                f"{row.contract_id}: discard private retained path not in non-deleted local inventory {retained_path!r}"
            )
    if row.privacy.strip().lower() not in {"local-only", "not-ported", "local-only/not-ported"}:
        errors.append(
            f"{row.contract_id}: discard private retained paths require local-only/not-ported privacy"
        )
    if not row.runtime_evidence.startswith("evidence://") or evidence_root is None:
        return errors + [f"{row.contract_id}: missing discard zero-caller search evidence"]
    evidence = _resolve_evidence(row.runtime_evidence, evidence_root)
    if not evidence:
        return errors + [f"{row.contract_id}: missing discard zero-caller search evidence"]
    if not all(
        [
            evidence.get("kind") == "local-zero-caller-search",
            isinstance(evidence.get("base_sha"), str),
            isinstance(evidence.get("target_sha"), str),
            isinstance(evidence.get("command"), str) and bool(evidence["command"].strip()),
            isinstance(evidence.get("query"), str) and bool(evidence["query"].strip()),
            isinstance(evidence.get("searched_scopes"), list)
            and bool(evidence["searched_scopes"])
            and all(isinstance(scope, str) and scope.strip() for scope in evidence["searched_scopes"]),
            isinstance(evidence.get("current_callers"), list),
            evidence.get("conclusion") == "zero-callers",
        ]
    ):
        return errors + [
            f"{row.contract_id}: malformed discard zero-caller search evidence {row.runtime_evidence!r}"
        ]
    if base_sha is None or target_sha is None or not _valid_sha_pair(evidence, base_sha, target_sha):
        return errors + [
            f"{row.contract_id}: discard zero-caller evidence SHA pair does not match validation context"
        ]
    if repo is None or _git_resolve_ref(repo, base_sha) != base_sha or _git_resolve_ref(repo, target_sha) != target_sha:
        return errors + [
            f"{row.contract_id}: discard zero-caller evidence SHA pair does not resolve in repository"
        ]
    if evidence["current_callers"]:
        errors.append(f"{row.contract_id}: discard zero-caller evidence current_callers must be empty")
    return errors


def validate_row(
    row: ManifestRow,
    repo_root: Path | None = None,
    *,
    repo: Path | None = None,
    evidence_root: Path | None = None,
    base_sha: str | None = None,
    target_sha: str | None = None,
    local_inventory_paths: set[str] | None = None,
) -> ValidationResult:
    """Validate a single portable contract row without accepting unsafe gaps."""
    errors: list[str] = []
    if row.classification not in CLASSIFICATIONS:
        errors.append(f"{row.contract_id}: unsupported classification {row.classification!r}")
    if row.classification == "port-core-required" and not all(
        [row.callers, row.tests, row.runtime_evidence, row.exit_condition]
    ):
        errors.append(
            f"{row.contract_id}: port-core-required requires callers, tests, runtime_evidence, and exit_condition"
        )
    elif row.classification == "port-core-required" and not row.retained_paths:
        errors.append(f"{row.contract_id}: port-core-required requires retained_paths")
    elif row.classification == "port-core-required" and not all(
        [row.upstream_equivalent_search, row.pristine_failure_test]
    ):
        errors.append(
            f"{row.contract_id}: port-core-required requires upstream_equivalent_search and pristine_failure_test"
        )
    if row.classification == "upstream-equivalent" and not row.callers:
        errors.append(f"{row.contract_id}: upstream-equivalent requires callers")
    elif row.classification == "upstream-equivalent" and not row.retained_paths:
        errors.append(f"{row.contract_id}: upstream-equivalent requires retained_paths")
    elif row.classification == "upstream-equivalent" and not all(
        [
            row.tests,
            row.runtime_evidence,
            row.upstream_code_paths,
            row.upstream_docs_paths,
            row.upstream_tests,
            row.runtime_wiring_paths,
        ]
    ):
        errors.append(
            f"{row.contract_id}: upstream-equivalent requires tests, runtime_evidence, upstream_code_paths, upstream_docs_paths, upstream_tests, and runtime_wiring_paths"
        )
    elif row.classification == "upstream-equivalent" and (
        row.upstream_equivalent_search or row.pristine_failure_test
    ):
        errors.append(
            f"{row.contract_id}: upstream-equivalent must not set core-only evidence records"
        )

    root = repo_root
    private_retained_paths = [path for path in row.retained_paths if _private_path(path)]
    if row.classification == "discard" and private_retained_paths:
        errors.extend(
            _validate_discard_private_paths(
                row,
                private_retained_paths,
                local_inventory_paths,
                repo,
                evidence_root,
                base_sha,
                target_sha,
            )
        )
    for retained_path in row.retained_paths:
        if _private_path(retained_path):
            if row.classification == "discard":
                continue
            if not _allows_private_retained_path(row, retained_path, repo, target_sha):
                if row.classification == "upstream-equivalent" and repo is not None and target_sha is not None:
                    errors.append(
                        f"{row.contract_id}: upstream-equivalent private retained path is not tracked at target {retained_path!r}"
                    )
                else:
                    errors.append(f"{row.contract_id}: private retained path {retained_path!r}")
        elif root is not None and not (root / retained_path).is_file():
            errors.append(f"{row.contract_id}: retained path does not exist {retained_path!r}")
    for test_path in row.tests:
        if _private_path(test_path):
            errors.append(f"{row.contract_id}: private test path {test_path!r}")
        elif root is not None and not (root / test_path).is_file():
            errors.append(f"{row.contract_id}: test path does not exist {test_path!r}")
    if row.classification in {"port-core-required", "upstream-equivalent"} and repo is not None:
        errors.extend(_validate_caller_mappings(row.contract_id, row.callers, repo))
    if row.classification == "upstream-equivalent" and repo is not None:
        for label, references in (
            ("upstream_code_paths", row.upstream_code_paths),
            ("upstream_docs_paths", row.upstream_docs_paths),
            ("upstream_tests", row.upstream_tests),
            ("runtime_wiring_paths", row.runtime_wiring_paths),
        ):
            errors.extend(_validate_repo_references(row.contract_id, label, references, repo))
    if (
        row.classification == "port-core-required"
        and repo is not None
        and evidence_root is not None
        and base_sha is not None
        and target_sha is not None
        and not any("requires" in error for error in errors)
    ):
        errors.extend(_validate_core_evidence(row, repo, evidence_root, base_sha, target_sha))
    return ValidationResult(errors)


def _load_inventory(path: Path) -> tuple[list[InventoryRow] | None, ValidationResult]:
    try:
        raw_rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, ValidationResult(["inventory: malformed evidence"])
    if not isinstance(raw_rows, list):
        return None, ValidationResult(["inventory: malformed evidence"])
    rows: list[InventoryRow] = []
    for raw_row in raw_rows:
        if not isinstance(raw_row, dict) or set(raw_row) != {
            "overlap",
            "path",
            "side",
            "status",
        }:
            return None, ValidationResult(["inventory: malformed evidence"])
        if not isinstance(raw_row["path"], str) or not raw_row["path"]:
            return None, ValidationResult(["inventory: malformed evidence"])
        if raw_row["side"] not in {"local", "upstream"}:
            return None, ValidationResult(["inventory: malformed evidence"])
        if not isinstance(raw_row["status"], str) or not isinstance(raw_row["overlap"], bool):
            return None, ValidationResult(["inventory: malformed evidence"])
        rows.append(InventoryRow(**raw_row))
    return rows, ValidationResult([])


def _load_conflict_ledger(path: Path) -> tuple[list[dict[str, str]] | None, ValidationResult]:
    try:
        lines = [
            line for line in path.read_text(encoding="utf-8").splitlines() if line.strip().startswith("|")
        ]
    except OSError:
        return None, ValidationResult(["ledger: evidence does not exist"])
    if len(lines) < 2:
        return None, ValidationResult(["ledger: no conflict rows"])
    headers = _split_cells(lines[0])
    duplicate_headers = sorted({header for header in headers if headers.count(header) > 1})
    if duplicate_headers:
        return None, ValidationResult([f"ledger: duplicate column header {duplicate_headers[0]!r}"])
    missing = [column for column in CONFLICT_LEDGER_COLUMNS if column not in headers]
    if missing:
        return None, ValidationResult([f"ledger: missing columns: {', '.join(missing)}"])
    if not _is_separator(_split_cells(lines[1])):
        return None, ValidationResult(["ledger: malformed table"])
    rows: list[dict[str, str]] = []
    for line in lines[2:]:
        cells = _split_cells(line)
        if _is_separator(cells):
            continue
        if len(cells) != len(headers):
            return None, ValidationResult(["ledger: malformed row"])
        rows.append(dict(zip(headers, cells, strict=True)))
    if not rows:
        return None, ValidationResult(["ledger: no conflict rows"])
    return rows, ValidationResult([])


def _manifest_conflict_ownership(
    path: Path,
    *,
    inventory_path: Path,
    repo: Path,
    evidence_root: Path,
    base_sha: str,
    target_sha: str,
) -> tuple[dict[str, list[tuple[str, str]]] | None, ValidationResult]:
    try:
        lines = [
            line for line in path.read_text(encoding="utf-8").splitlines() if line.strip().startswith("|")
        ]
    except OSError:
        return None, ValidationResult(["manifest: evidence does not exist"])
    if len(lines) < 2:
        return None, ValidationResult(["manifest: no contract rows"])
    headers = _split_cells(lines[0])
    duplicate_headers = sorted({header for header in headers if headers.count(header) > 1})
    if duplicate_headers:
        return None, ValidationResult([f"manifest: duplicate column header {duplicate_headers[0]!r}"])
    missing = [column for column in MANIFEST_COLUMNS if column not in headers]
    if missing:
        return None, ValidationResult([f"manifest: missing columns: {', '.join(missing)}"])
    if not _is_separator(_split_cells(lines[1])):
        return None, ValidationResult(["manifest: malformed table"])
    rows: list[dict[str, str]] = []
    for line in lines[2:]:
        cells = _split_cells(line)
        if _is_separator(cells):
            continue
        if len(cells) != len(headers):
            return None, ValidationResult(["manifest: malformed row"])
        rows.append(dict(zip(headers, cells, strict=True)))
    if not rows:
        return None, ValidationResult(["manifest: no contract rows"])
    manifest_result = validate_manifest(
        path,
        repo_root=repo,
        inventory_path=inventory_path,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=base_sha,
        target_sha=target_sha,
    )
    ownership: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        for retained_path in _split_values(row["retained_paths"]):
            ownership.setdefault(retained_path, []).append(
                (row["contract_id"], row["classification"])
            )
    return ownership, manifest_result


def _actual_overlap_paths(rows: Sequence[InventoryRow]) -> list[str]:
    sides: dict[str, set[str]] = {}
    for row in rows:
        if row.status != "D":
            sides.setdefault(row.path, set()).add(row.side)
    return sorted(path for path, path_sides in sides.items() if path_sides == {"local", "upstream"})


def validate_conflicts(
    inventory_path: Path,
    manifest_path: Path,
    ledger_path: Path,
    *,
    repo: Path | None = None,
    evidence_root: Path | None = None,
    base_sha: str | None = None,
    target_sha: str | None = None,
) -> ValidationResult:
    """Fail closed unless the ledger exactly covers required live-contract paths."""
    inventory_rows, inventory_result = _load_inventory(inventory_path)
    if inventory_rows is None:
        return inventory_result
    ledger_rows, ledger_result = _load_conflict_ledger(ledger_path)
    if ledger_rows is None:
        return ledger_result

    context_errors = []
    if repo is None:
        context_errors.append("conflicts: missing repo context")
    if evidence_root is None:
        context_errors.append("conflicts: missing evidence_root context")
    if base_sha is None:
        context_errors.append("conflicts: missing base_sha context")
    if target_sha is None:
        context_errors.append("conflicts: missing target_sha context")
    if context_errors:
        return ValidationResult(context_errors)

    errors: list[str] = []
    ledger_rows_by_path: dict[str, list[dict[str, str]]] = {}
    for row in ledger_rows:
        path = row["path"]
        if not path:
            continue
        ledger_rows_by_path.setdefault(path, []).append(row)
        if len(ledger_rows_by_path[path]) == 2:
            errors.append(f"conflicts: duplicate ledger path {path!r}")
    for row in ledger_rows:
        path = row["path"]
        if not path:
            errors.append("conflicts: blank path")
            continue
        for column in CONFLICT_LEDGER_COLUMNS[1:]:
            if not row[column]:
                errors.append(f"conflicts: blank {column} for {path!r}")
        if row["decision"] and row["decision"] not in CLASSIFICATIONS:
            errors.append(f"conflicts: unsupported decision for {path!r}: {row['decision']!r}")

    ownership, manifest_result = _manifest_conflict_ownership(
        manifest_path,
        inventory_path=inventory_path,
        repo=repo,
        evidence_root=evidence_root,
        base_sha=base_sha,
        target_sha=target_sha,
    )
    if ownership is None:
        errors.extend(manifest_result.errors)
        return ValidationResult(errors)
    errors.extend(manifest_result.errors)

    actual_path_set = set(_actual_overlap_paths(inventory_rows))
    manifest_paths = set(ownership)
    manifest_overlap_paths = actual_path_set.intersection(manifest_paths)
    required_audit_paths = {
        path
        for path in TASK5_REQUIRED_CONFLICT_PATHS
        if _git_has_blob(repo, f"{target_sha}:{path}")
    }
    for path in sorted(manifest_overlap_paths):
        if not ledger_rows_by_path.get(path):
            errors.append(f"conflicts: manifest overlap path missing from ledger {path!r}")

    for path in sorted(required_audit_paths - manifest_overlap_paths):
        if not ledger_rows_by_path.get(path):
            errors.append(f"conflicts: required audit path missing from ledger {path!r}")

    owned_ledger_paths = manifest_overlap_paths | required_audit_paths.intersection(
        manifest_paths
    )
    for path in sorted(owned_ledger_paths):
        manifest_owners = ownership[path]
        unique_owner_rows = sorted(set(manifest_owners))
        if len(manifest_owners) > len(unique_owner_rows):
            errors.append(f"conflicts: overlap path claimed more than once in manifest {path!r}")
        classifications = sorted({classification for _, classification in unique_owner_rows})
        if len(classifications) > 1:
            continue
        path_rows = ledger_rows_by_path.get(path, [])
        if len(path_rows) != 1:
            continue
        ledger_row = path_rows[0]
        expected_contract = ";".join(sorted({owner for owner, _ in unique_owner_rows}))
        if ledger_row["local_contract"] != expected_contract:
            errors.append(
                f"conflicts: local_contract mismatch for {path!r}: "
                f"expected {expected_contract!r}, got {ledger_row['local_contract']!r}"
            )
        if classifications and ledger_row["decision"] != classifications[0]:
            errors.append(
                f"conflicts: decision mismatch for {path!r}: "
                f"expected {classifications[0]!r}, got {ledger_row['decision']!r}"
            )

    for path in sorted(required_audit_paths - manifest_paths):
        path_rows = ledger_rows_by_path.get(path, [])
        if len(path_rows) != 1:
            continue
        ledger_row = path_rows[0]
        target_only = path not in actual_path_set and not _git_has_blob(
            repo, f"{base_sha}:{path}"
        )
        expected_contract = (
            "target-provided-required-audit" if target_only else "required-audit"
        )
        if ledger_row["local_contract"] != expected_contract:
            errors.append(
                f"conflicts: local_contract mismatch for required audit path {path!r}: "
                f"expected {expected_contract!r}, got {ledger_row['local_contract']!r}"
            )
        if ledger_row["decision"] != "upstream-equivalent":
            errors.append(
                f"conflicts: decision mismatch for required audit path {path!r}: "
                "expected 'upstream-equivalent', "
                f"got {ledger_row['decision']!r}"
            )

    required_paths = manifest_overlap_paths | required_audit_paths
    for path in sorted(set(ledger_rows_by_path) - required_paths):
        errors.append(f"conflicts: unexpected ledger path {path!r}")
    return ValidationResult(errors)


def validate_manifest(
    path: Path,
    repo_root: Path | None = None,
    inventory_path: Path | None = None,
    *,
    repo: Path | None = None,
    evidence_root: Path | None = None,
    base_sha: str | None = None,
    target_sha: str | None = None,
    check_paths: bool = True,
) -> ValidationResult:
    """Validate a contract manifest and every filesystem claim it makes."""
    try:
        headers, raw_rows = parse_markdown_table(path)
    except OSError:
        return ValidationResult(["manifest: evidence does not exist"])
    missing = [column for column in MANIFEST_COLUMNS if column not in headers]
    if missing:
        return ValidationResult([f"manifest: missing columns: {', '.join(missing)}"])
    if not raw_rows:
        return ValidationResult(["manifest: no contract rows"])

    errors: list[str] = []
    seen: set[str] = set()
    claimed_paths: dict[str, list[tuple[str, str]]] = {}
    root = (repo_root or Path.cwd()) if check_paths else None
    inventory_rows: list[InventoryRow] | None = None
    local_paths: set[str] | None = None
    if inventory_path is not None:
        inventory_rows, inventory_result = _load_inventory(inventory_path)
        errors.extend(inventory_result.errors)
        if inventory_rows is not None:
            local_paths = {
                row.path for row in inventory_rows if row.side == "local" and row.status != "D"
            }
    for values in raw_rows:
        row = ManifestRow(
            contract_id=values["contract_id"],
            classification=values["classification"],
            callers=_split_values(values["callers"]),
            retained_paths=_split_values(values["retained_paths"]),
            tests=_split_values(values["tests"]),
            runtime_evidence=values["runtime_evidence"],
            privacy=values["privacy"],
            exit_condition=values["exit_condition"],
            upstream_equivalent_search=values["upstream_equivalent_search"],
            pristine_failure_test=values["pristine_failure_test"],
            upstream_code_paths=_split_values(values["upstream_code_paths"]),
            upstream_docs_paths=_split_values(values["upstream_docs_paths"]),
            upstream_tests=_split_values(values["upstream_tests"]),
            runtime_wiring_paths=_split_values(values["runtime_wiring_paths"]),
        )
        if not row.contract_id:
            errors.append("manifest: empty contract_id")
        elif row.contract_id == "remaining-local-delta":
            errors.append(
                "manifest: synthetic catch-all contract_id 'remaining-local-delta' is not allowed"
            )
        elif row.contract_id in seen:
            errors.append(f"{row.contract_id}: duplicate contract_id")
        seen.add(row.contract_id)
        errors.extend(
            validate_row(
                row,
                root,
                repo=repo,
                evidence_root=evidence_root,
                base_sha=base_sha,
                target_sha=target_sha,
                local_inventory_paths=local_paths,
            ).errors
        )
        for retained_path in row.retained_paths:
            claimed_paths.setdefault(retained_path, []).append(
                (row.contract_id, row.classification)
            )
    for retained_path, owner_rows in sorted(claimed_paths.items()):
        classifications = sorted({classification for _, classification in owner_rows})
        if len(classifications) > 1:
            formatted = ", ".join(repr(classification) for classification in classifications)
            errors.append(
                f"manifest: ambiguous classifications for retained path {retained_path!r}: "
                f"{formatted}"
            )
    if local_paths is not None:
        for local_path in sorted(local_paths):
            owners = [owner for owner, _ in claimed_paths.get(local_path, [])]
            if len(owners) > len(set(owners)):
                errors.append(
                    f"manifest: local inventory path classified more than once {local_path!r}"
                )
    return ValidationResult(errors)


def _default_run(command: list[str]) -> str:
    return subprocess.check_output(command, text=True, encoding="utf-8")


def _diff_paths(output: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) < 2:
            continue
        result.append((fields[0], fields[-1]))
    return result


def collect_inventory(
    *,
    local_ref: str,
    upstream_ref: str,
    run: Callable[[list[str]], str] = _default_run,
) -> list[InventoryRow]:
    """Compare both refs with their merge base using stable, path-sorted rows."""
    merge_base = run(["git", "merge-base", local_ref, upstream_ref]).strip()
    local = _diff_paths(run(["git", "diff", "--name-status", f"{merge_base}..{local_ref}"]))
    upstream = _diff_paths(
        run(["git", "diff", "--name-status", f"{merge_base}..{upstream_ref}"])
    )
    local_paths = {path for _, path in local}
    upstream_paths = {path for _, path in upstream}
    rows = [
        *(InventoryRow(path, "local", status, path in upstream_paths) for status, path in local),
        *(InventoryRow(path, "upstream", status, path in local_paths) for status, path in upstream),
    ]
    return sorted(rows, key=lambda row: (row.path, row.side, row.status))


def inventory_json(rows: Sequence[InventoryRow]) -> str:
    """Serialize inventory without clocks or other nondeterministic metadata."""
    return json.dumps([asdict(row) for row in rows], separators=(",", ":"), sort_keys=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    inventory = subcommands.add_parser("inventory")
    inventory.add_argument("--local-ref", required=True)
    inventory.add_argument("--upstream-ref", required=True)
    manifest = subcommands.add_parser("validate-manifest")
    manifest.add_argument("path", type=Path)
    manifest.add_argument("--inventory", type=Path, required=True)
    manifest.add_argument("--repo", type=Path, required=True)
    manifest.add_argument("--evidence-root", type=Path, required=True)
    manifest.add_argument("--base-sha", required=True)
    manifest.add_argument("--target-sha", required=True)
    conflicts = subcommands.add_parser("validate-conflicts")
    conflicts.add_argument("--inventory", type=Path, required=True)
    conflicts.add_argument("--manifest", type=Path, required=True)
    conflicts.add_argument("--ledger", type=Path, required=True)
    conflicts.add_argument("--repo", type=Path, required=True)
    conflicts.add_argument("--evidence-root", type=Path, required=True)
    conflicts.add_argument("--base-sha", required=True)
    conflicts.add_argument("--target-sha", required=True)
    args = parser.parse_args(argv)
    if args.command == "inventory":
        print(inventory_json(collect_inventory(local_ref=args.local_ref, upstream_ref=args.upstream_ref)))
        return 0
    if args.command == "validate-manifest":
        result = validate_manifest(
            args.path,
            repo_root=args.repo,
            inventory_path=args.inventory,
            repo=args.repo,
            evidence_root=args.evidence_root,
            base_sha=args.base_sha,
            target_sha=args.target_sha,
        )
    else:
        result = validate_conflicts(
            args.inventory,
            args.manifest,
            args.ledger,
            repo=args.repo,
            evidence_root=args.evidence_root,
            base_sha=args.base_sha,
            target_sha=args.target_sha,
        )
    for error in result.errors:
        print(error)
    return int(bool(result.errors))


if __name__ == "__main__":
    raise SystemExit(main())

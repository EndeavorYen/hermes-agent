"""Deterministic inventory and contract validation for Hermes upgrades."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import asdict, dataclass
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
)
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


def validate_row(row: ManifestRow, repo_root: Path | None = None) -> ValidationResult:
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
    elif row.classification == "upstream-equivalent" and not all(
        [row.tests, row.runtime_evidence, row.upstream_equivalent_search]
    ):
        errors.append(
            f"{row.contract_id}: upstream-equivalent requires tests, runtime_evidence, and upstream_equivalent_search"
        )

    root = repo_root
    for retained_path in row.retained_paths:
        if _private_path(retained_path):
            errors.append(f"{row.contract_id}: private retained path {retained_path!r}")
        elif root is not None and not (root / retained_path).is_file():
            errors.append(f"{row.contract_id}: retained path does not exist {retained_path!r}")
    for test_path in row.tests:
        if _private_path(test_path):
            errors.append(f"{row.contract_id}: private test path {test_path!r}")
        elif root is not None and not (root / test_path).is_file():
            errors.append(f"{row.contract_id}: test path does not exist {test_path!r}")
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


def validate_manifest(
    path: Path, repo_root: Path | None = None, inventory_path: Path | None = None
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
    claimed_paths: dict[str, int] = {}
    root = repo_root or Path.cwd()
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
        )
        if not row.contract_id:
            errors.append("manifest: empty contract_id")
        elif row.contract_id in seen:
            errors.append(f"{row.contract_id}: duplicate contract_id")
        seen.add(row.contract_id)
        errors.extend(validate_row(row, root).errors)
        for retained_path in row.retained_paths:
            claimed_paths[retained_path] = claimed_paths.get(retained_path, 0) + 1
    if inventory_path is not None:
        inventory_rows, inventory_result = _load_inventory(inventory_path)
        errors.extend(inventory_result.errors)
        if inventory_rows is not None:
            local_paths = {
                row.path for row in inventory_rows if row.side == "local" and row.status != "D"
            }
            for local_path in sorted(local_paths):
                claims = claimed_paths.get(local_path, 0)
                if claims == 0:
                    errors.append(f"manifest: local inventory path unclassified {local_path!r}")
                elif claims > 1:
                    errors.append(
                        f"manifest: local inventory path classified more than once {local_path!r}"
                    )
    return ValidationResult(errors)


def _default_run(command: list[str]) -> str:
    return subprocess.check_output(command, text=True)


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
    args = parser.parse_args(argv)
    if args.command == "inventory":
        print(inventory_json(collect_inventory(local_ref=args.local_ref, upstream_ref=args.upstream_ref)))
        return 0
    result = validate_manifest(args.path, inventory_path=args.inventory)
    for error in result.errors:
        print(error)
    return int(bool(result.errors))


if __name__ == "__main__":
    raise SystemExit(main())

"""Fail-closed evidence checks for a Hermes release-upgrade acceptance run."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import yaml

if __package__ in {None, ""}:
    _REPO_ROOT = Path(__file__).resolve().parents[1]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))

from scripts.hermes_upgrade_inventory import parse_markdown_table


@dataclass(frozen=True)
class ValidationResult:
    errors: list[str]


PRISTINE_V020_SHA = "3c27eb6234bf91b8ceee9e9071591b31e9b148cb"
PRISTINE_TABLE_COLUMNS = (
    "Reproducible test",
    "Normalized assertion fingerprint",
    "Classification",
)

_REHEARSAL_DISABLED_PROVIDER = "rehearsal-disabled"
_REHEARSAL_LOOPBACK_HOST = "127.0.0.1"
_REHEARSAL_SINK_PROXY = "http://127.0.0.1:9"


def _load_evidence(path: Path, label: str) -> tuple[dict[str, Any] | None, ValidationResult]:
    if not path.is_file():
        return None, ValidationResult([f"{label}: evidence does not exist"])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, ValidationResult([f"{label}: malformed evidence"])
    if not isinstance(data, dict):
        return None, ValidationResult([f"{label}: malformed evidence"])
    errors: list[str] = []
    if not isinstance(data.get("candidate_sha"), str) or not data["candidate_sha"]:
        errors.append(f"{label}: missing candidate_sha")
    if not isinstance(data.get("exit_code"), int):
        errors.append(f"{label}: missing exit_code")
    if not isinstance(data.get("failures"), list) or not all(
        isinstance(failure, str) and failure for failure in data.get("failures", [])
    ):
        errors.append(f"{label}: missing failures")
    return data, ValidationResult(errors)


def parse_test_log(log: Path, exit_code_path: Path, candidate_sha: str, output: Path) -> dict[str, Any]:
    """Convert a pytest log and saved exit status into canonical JSON evidence."""
    exit_code = int(exit_code_path.read_text(encoding="utf-8").strip())
    failures = re.findall(
        r"^FAILED\s+(\S+)", log.read_text(encoding="utf-8"), flags=re.MULTILINE
    )
    result = {
        "candidate_sha": candidate_sha,
        "exit_code": exit_code,
        "failures": failures,
    }
    output.write_text(json.dumps(result, sort_keys=True) + "\n", encoding="utf-8")
    return result


def list_failures(path: Path) -> tuple[list[str], ValidationResult]:
    data, result = _load_evidence(path, "evidence")
    return (data or {}).get("failures", []), result


def _validate_pristine_markdown(path: Path) -> ValidationResult:
    if not path.is_file():
        return ValidationResult(["pristine: evidence does not exist"])
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ValidationResult(["pristine: malformed markdown"])
    if PRISTINE_V020_SHA not in text:
        return ValidationResult(["pristine: markdown missing exact-tag SHA"])
    if not re.search(r"(?m)^- Platform:\s*\S", text):
        return ValidationResult(["pristine: markdown missing platform provenance"])
    if not re.search(r"(?m)^- Install command: `[^`]+`", text):
        return ValidationResult(["pristine: markdown missing install command"])
    if not re.search(r"(?m)^- Full-suite command: `[^`]+`", text):
        return ValidationResult(["pristine: markdown missing full-suite command"])
    totals = re.search(
        r"(\d[\d,]*) test files,\s*(\d[\d,]*) passed tests,\s*and\s*(\d[\d,]*) failed tests",
        text,
    )
    if not totals:
        return ValidationResult(["pristine: markdown missing suite totals"])
    headers, rows = parse_markdown_table(path)
    if tuple(headers) != PRISTINE_TABLE_COLUMNS or not rows:
        return ValidationResult(["pristine: markdown missing reproducible failure rows"])
    failed_count = int(totals.group(3).replace(",", ""))
    reproduced = re.search(r"The (\d[\d,]*) rows below reproduced", text)
    if not reproduced or int(reproduced.group(1).replace(",", "")) != len(rows):
        return ValidationResult(["pristine: markdown has inconsistent reproducible totals"])
    if failed_count != len(rows):
        return ValidationResult(["pristine: markdown failure total does not match reproducible rows"])
    for row in rows:
        nodeid = row["Reproducible test"]
        if not nodeid.startswith("`tests/") or "::" not in nodeid or not nodeid.endswith("`"):
            return ValidationResult(["pristine: markdown has malformed reproducible node ID"])
        if not row["Normalized assertion fingerprint"]:
            return ValidationResult(["pristine: markdown has missing failure fingerprint"])
        if not row["Classification"]:
            return ValidationResult(["pristine: markdown has missing failure classification"])
    normalized = re.sub(r"\s+", " ", text.lower())
    if "## candidate comparison rule" not in normalized:
        return ValidationResult(["pristine: markdown missing candidate comparison rule"])
    if "same normalized fingerprint and classification" not in normalized or "new node id" not in normalized:
        return ValidationResult(["pristine: markdown has incomplete candidate comparison rule"])
    return ValidationResult([])


def validate_pristine(path: Path, candidate_sha: str | None = None) -> ValidationResult:
    if path.suffix.lower() in {".md", ".markdown"}:
        return _validate_pristine_markdown(path)
    data, result = _load_evidence(path, "pristine")
    errors = list(result.errors)
    if data and candidate_sha and data.get("candidate_sha") != candidate_sha:
        errors.append(
            f"pristine: candidate_sha {data.get('candidate_sha')!r} does not match {candidate_sha!r}"
        )
    return ValidationResult(errors)


def compare_baseline(pristine: Path, candidate: Path, candidate_sha: str) -> ValidationResult:
    baseline_data, baseline_result = _load_evidence(pristine, "pristine")
    candidate_data, candidate_result = _load_evidence(candidate, "candidate")
    errors = [*baseline_result.errors, *candidate_result.errors]
    if candidate_data and candidate_data.get("candidate_sha") != candidate_sha:
        errors.append(
            f"candidate: candidate_sha {candidate_data.get('candidate_sha')!r} does not match {candidate_sha!r}"
        )
    if baseline_data and candidate_data:
        baseline_failures = set(baseline_data.get("failures", []))
        for failure in candidate_data.get("failures", []):
            if failure not in baseline_failures:
                errors.append(f"candidate: failure not in pristine baseline: {failure}")
    return ValidationResult(errors)


def _known_gateway_platforms() -> set[str]:
    """Return every built-in and bundled plugin messaging platform name."""
    from gateway.config import Platform

    names = {member.value for member in Platform}
    plugin_root = Path(__file__).resolve().parents[1] / "plugins" / "platforms"
    if plugin_root.is_dir():
        for child in plugin_root.iterdir():
            if child.is_dir() and (
                (child / "plugin.yaml").is_file() or (child / "plugin.yml").is_file()
            ):
                names.add(child.name)
    return names


def _blank_external_urls(value: Any) -> Any:
    """Remove configured HTTP(S) egress targets from a disposable config."""
    if isinstance(value, dict):
        for key, child in list(value.items()):
            if key in {"provider", "model_provider"} and isinstance(child, str) and child:
                value[key] = _REHEARSAL_DISABLED_PROVIDER
            else:
                value[key] = _blank_external_urls(child)
        return value
    if isinstance(value, list):
        return [_blank_external_urls(child) for child in value]
    if isinstance(value, str) and value.strip().lower().startswith(("http://", "https://")):
        return ""
    return value


def _set_platform_state(block: dict[str, Any], *, enabled: bool, api_port: int) -> None:
    block["enabled"] = enabled
    block["gateway_restart_notification"] = False
    if enabled:
        block.update(
            {
                "host": _REHEARSAL_LOOPBACK_HOST,
                "port": api_port,
            }
        )
        extra = block.get("extra")
        if not isinstance(extra, dict):
            extra = {}
            block["extra"] = extra
        extra.update({"host": _REHEARSAL_LOOPBACK_HOST, "port": api_port})


def _prepare_config(path: Path, api_port: int, api_key: str) -> None:
    if path.is_symlink():
        raise ValueError(f"rehearsal config must not be a symlink: {path}")
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"rehearsal config is unreadable: {path}") from exc
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError(f"rehearsal config must be a mapping: {path}")

    config = _blank_external_urls(loaded)
    platform_names = _known_gateway_platforms()

    platforms = config.get("platforms")
    if not isinstance(platforms, dict):
        platforms = {}
        config["platforms"] = platforms
    for name in sorted(platform_names):
        platform = platforms.get(name)
        if not isinstance(platform, dict):
            platform = {}
            platforms[name] = platform
        _set_platform_state(platform, enabled=name == "api_server", api_port=api_port)
    platforms["api_server"]["key"] = api_key
    platforms["api_server"]["extra"]["key"] = api_key

    gateway = config.get("gateway")
    if not isinstance(gateway, dict):
        gateway = {}
        config["gateway"] = gateway
    gateway["multiplex_profiles"] = False
    gateway_platforms = gateway.get("platforms")
    if not isinstance(gateway_platforms, dict):
        gateway_platforms = {}
        gateway["platforms"] = gateway_platforms
    for name, platform in list(gateway_platforms.items()):
        if isinstance(platform, dict):
            _set_platform_state(
                platform, enabled=name == "api_server", api_port=api_port
            )
    api_server = gateway.get("api_server")
    if not isinstance(api_server, dict):
        api_server = {}
        gateway["api_server"] = api_server
    _set_platform_state(api_server, enabled=True, api_port=api_port)
    api_server["key"] = api_key
    api_server["extra"]["key"] = api_key

    for name in platform_names:
        direct = config.get(name)
        if isinstance(direct, dict):
            _set_platform_state(
                direct, enabled=name == "api_server", api_port=api_port
            )
            if name == "api_server":
                direct["key"] = api_key
                direct["extra"]["key"] = api_key
        nested = gateway.get(name)
        if isinstance(nested, dict):
            _set_platform_state(
                nested, enabled=name == "api_server", api_port=api_port
            )
            if name == "api_server":
                nested["key"] = api_key
                nested["extra"]["key"] = api_key

    providers = config.get("providers")
    if not isinstance(providers, dict):
        providers = {}
        config["providers"] = providers
    for name, provider in list(providers.items()):
        if not isinstance(provider, dict):
            provider = {}
            providers[name] = provider
        provider["enabled"] = False
    providers.setdefault(_REHEARSAL_DISABLED_PROVIDER, {})["enabled"] = False

    custom_providers = config.get("custom_providers")
    if isinstance(custom_providers, list):
        for provider in custom_providers:
            if isinstance(provider, dict):
                provider["enabled"] = False
                for key in ("api", "url", "base_url", "api_key", "key_env"):
                    if key in provider:
                        provider[key] = ""

    model = config.get("model")
    if isinstance(model, str):
        model = {"default": model}
        config["model"] = model
    if not isinstance(model, dict):
        model = {}
        config["model"] = model
    model["provider"] = _REHEARSAL_DISABLED_PROVIDER
    for section_name in ("fallback_model", "image_gen", "video_gen"):
        section = config.get(section_name)
        if isinstance(section, str):
            section = {"model": section}
            config[section_name] = section
        if not isinstance(section, dict):
            section = {}
            config[section_name] = section
        section["provider"] = _REHEARSAL_DISABLED_PROVIDER

    hooks = config.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        config["hooks"] = hooks
    hooks["outbound"] = []

    cron = config.get("cron")
    if not isinstance(cron, dict):
        cron = {}
        config["cron"] = cron
    cron["provider"] = ""
    cron["model_provider"] = _REHEARSAL_DISABLED_PROVIDER
    chronos = cron.get("chronos")
    if not isinstance(chronos, dict):
        chronos = {}
        cron["chronos"] = chronos
    for key in ("portal_url", "callback_url", "nas_jwks_url"):
        chronos[key] = ""

    model_catalog = config.get("model_catalog")
    if not isinstance(model_catalog, dict):
        model_catalog = {}
        config["model_catalog"] = model_catalog
    model_catalog["enabled"] = False
    kanban = config.get("kanban")
    if not isinstance(kanban, dict):
        kanban = {}
        config["kanban"] = kanban
    kanban["dispatch_in_gateway"] = False

    mode = path.stat().st_mode & 0o777
    path.write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    path.chmod(mode)


def _pause_copied_jobs(path: Path) -> int:
    if path.is_symlink():
        raise ValueError(f"rehearsal jobs file must not be a symlink: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"rehearsal jobs file is unreadable: {path}") from exc
    jobs = data if isinstance(data, list) else data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise ValueError(f"rehearsal jobs file has no jobs list: {path}")
    paused = 0
    for job in jobs:
        if not isinstance(job, dict):
            continue
        job["enabled"] = False
        job["state"] = "paused"
        paused += 1
    mode = path.stat().st_mode & 0o777
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    path.chmod(mode)
    return paused


def prepare_rehearsal(home: Path, api_port: int) -> dict[str, Any]:
    """Make a copied Hermes home fail closed, with only a loopback API listener."""
    if not 1 <= api_port <= 65535:
        raise ValueError("rehearsal API port must be between 1 and 65535")
    home.mkdir(parents=True, exist_ok=True)
    home = home.resolve()
    api_key = secrets.token_urlsafe(32)

    config_paths = [home / "config.yaml"]
    profiles = home / "profiles"
    if profiles.is_dir():
        config_paths.extend(sorted(profiles.glob("*/config.yaml")))
    prepared_configs = 0
    for config_path in config_paths:
        if config_path.is_file():
            _prepare_config(config_path, api_port, api_key)
            prepared_configs += 1

    jobs_paths = [home / "cron" / "jobs.json"]
    if profiles.is_dir():
        jobs_paths.extend(sorted(profiles.glob("*/cron/jobs.json")))
    paused_jobs = sum(
        _pause_copied_jobs(jobs_path)
        for jobs_path in jobs_paths
        if jobs_path.is_file()
    )

    safe_env = home / ".env"
    if safe_env.is_symlink():
        raise ValueError(f"rehearsal .env must not be a symlink: {safe_env}")
    safe_env.write_text(
        "\n".join(
            (
                "# Generated for disposable offline rehearsal; copied secrets removed.",
                "HERMES_SAFE_MODE=1",
                "GATEWAY_MULTIPLEX_PROFILES=false",
                "API_SERVER_ENABLED=true",
                f"API_SERVER_HOST={_REHEARSAL_LOOPBACK_HOST}",
                f"API_SERVER_PORT={api_port}",
                f"API_SERVER_KEY={api_key}",
                f"HTTP_PROXY={_REHEARSAL_SINK_PROXY}",
                f"HTTPS_PROXY={_REHEARSAL_SINK_PROXY}",
                f"ALL_PROXY={_REHEARSAL_SINK_PROXY}",
                "NO_PROXY=127.0.0.1,localhost,::1",
                "",
            )
        ),
        encoding="utf-8",
    )
    safe_env.chmod(0o600)

    for pending_update in (
        home / ".update_pending.json",
        home / ".update_pending.claimed.json",
    ):
        if pending_update.is_file() and not pending_update.is_symlink():
            pending_update.unlink()

    result = {"api_port": api_port, "home": str(home), "isolated_home": True}
    marker = {
        **result,
        "network_isolation": "loopback_api_only",
        "prepared_config_count": prepared_configs,
        "paused_job_count": paused_jobs,
        "copied_secrets_removed": True,
    }
    (home / "rehearsal.json").write_text(
        json.dumps(marker, sort_keys=True) + "\n", encoding="utf-8"
    )
    return result


def validate_copied_home(home: Path) -> ValidationResult:
    marker = home / "copied-home.json"
    if not marker.is_file():
        return ValidationResult(["copied-home: missing copied-home.json"])
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ValidationResult(["copied-home: malformed copied-home.json"])
    if not isinstance(data, dict):
        return ValidationResult(["copied-home: malformed copied-home.json"])
    for key in ("source_config", "destination_config", "migration_output"):
        if not isinstance(data.get(key), str) or not data[key]:
            return ValidationResult([f"copied-home: missing {key}"])
    candidate_sha = data.get("candidate_sha")
    if not isinstance(candidate_sha, str) or not candidate_sha:
        return ValidationResult(["copied-home: missing candidate_sha"])
    try:
        source = json.loads((home / data["source_config"]).read_text(encoding="utf-8"))
        destination = json.loads(
            (home / data["destination_config"]).read_text(encoding="utf-8")
        )
        migration = json.loads(
            (home / data["migration_output"]).read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return ValidationResult(["copied-home: malformed config evidence"])
    if not all(isinstance(item, dict) for item in (source, destination, migration)):
        return ValidationResult(["copied-home: malformed config evidence"])

    errors: list[str] = []
    if source.get("schema_version") != 23:
        errors.append("copied-home: source schema_version is not 23")
    source_delegation = source.get("delegation")
    if not isinstance(source_delegation, dict) or source_delegation.get("max_async_children") != 3:
        errors.append("copied-home: source max_async_children is not 3")
    if destination.get("schema_version") != 33:
        errors.append("copied-home: destination schema_version is not 33")
    destination_delegation = destination.get("delegation")
    if not isinstance(destination_delegation, dict):
        errors.append("copied-home: destination delegation is missing")
    else:
        if "max_async_children" in destination_delegation:
            errors.append("copied-home: destination retains max_async_children")
        if destination_delegation.get("max_concurrent_children") != 3:
            errors.append("copied-home: destination max_concurrent_children is not 3")
    if migration.get("migration_status") != "passed":
        errors.append("copied-home: migration output is not passed")
    if migration.get("candidate_sha") != candidate_sha:
        errors.append(
            f"copied-home: migration output candidate_sha {migration.get('candidate_sha')!r} does not match {candidate_sha!r}"
        )
    return ValidationResult(errors)


def validate_rehearsal(path: Path) -> ValidationResult:
    data, result = _load_evidence(path, "rehearsal")
    errors = list(result.errors)
    if data and data.get("exit_code") != 0:
        errors.append("rehearsal: exit_code is not 0")
    return ValidationResult(errors)


def _git_ref(repo: Path, ref: str) -> str | None:
    completed = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", ref],
        text=True,
        capture_output=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


def validate_role_shas(repo: Path, accepted_sha: str) -> ValidationResult:
    errors: list[str] = []
    for role in ("local/main", "runtime/current"):
        actual = _git_ref(repo, role)
        if actual != accepted_sha:
            errors.append(f"{role}: SHA {actual or 'missing'} does not match {accepted_sha}")
    return ValidationResult(errors)


def validate_matrix(path: Path) -> ValidationResult:
    try:
        headers, rows = parse_markdown_table(path)
    except OSError:
        return ValidationResult(["matrix: evidence does not exist"])
    required = ("requirement_id", "evidence")
    missing = [column for column in required if column not in headers]
    if missing:
        return ValidationResult([f"matrix: missing columns: {', '.join(missing)}"])
    if not rows:
        return ValidationResult(["matrix: no requirement rows"])
    errors: list[str] = []
    for row in rows:
        requirement_id = row["requirement_id"]
        evidence = [item.strip() for item in row["evidence"].split(";") if item.strip()]
        if not requirement_id:
            errors.append("matrix: empty requirement_id")
        if not evidence:
            errors.append(f"{requirement_id}: missing evidence")
        for evidence_path in evidence:
            if not (path.parent / evidence_path).is_file():
                errors.append(f"{requirement_id}: evidence does not exist {evidence_path!r}")
    return ValidationResult(errors)


def validate_runbook(path: Path) -> ValidationResult:
    try:
        is_empty = not path.read_text(encoding="utf-8").strip()
    except OSError:
        is_empty = True
    if is_empty:
        return ValidationResult(["runbook: missing or empty"])
    return ValidationResult([])


def _print_result(result: ValidationResult) -> int:
    for error in result.errors:
        print(error)
    return int(bool(result.errors))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    matrix = commands.add_parser("validate-matrix")
    matrix.add_argument("path", type=Path)
    parse_log = commands.add_parser("parse-test-log")
    parse_log.add_argument("--log", type=Path, required=True)
    parse_log.add_argument("--exit-code", type=Path, required=True)
    parse_log.add_argument("--candidate-sha", required=True)
    parse_log.add_argument("--json", type=Path, required=True)
    failures = commands.add_parser("list-failures")
    failures.add_argument("path", type=Path)
    pristine = commands.add_parser("validate-pristine")
    pristine.add_argument("path", type=Path)
    compare = commands.add_parser("compare-baseline")
    compare.add_argument("--pristine", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    compare.add_argument("--candidate-sha", required=True)
    rehearsal = commands.add_parser("prepare-rehearsal")
    rehearsal.add_argument("--home", type=Path, required=True)
    rehearsal.add_argument("--api-port", type=int, required=True)
    copied_home = commands.add_parser("validate-copied-home")
    copied_home.add_argument("path", type=Path)
    rehearsal_validation = commands.add_parser("validate-rehearsal")
    rehearsal_validation.add_argument("path", type=Path)
    roles = commands.add_parser("validate-role-shas")
    roles.add_argument("--repo", type=Path, required=True)
    roles.add_argument("--accepted-sha", required=True)
    runbook = commands.add_parser("validate-runbook")
    runbook.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    if args.command == "validate-matrix":
        return _print_result(validate_matrix(args.path))
    if args.command == "parse-test-log":
        try:
            parse_test_log(args.log, args.exit_code, args.candidate_sha, args.json)
        except (OSError, UnicodeError, ValueError):
            print("parse-test-log: malformed input")
            return 1
        return 0
    if args.command == "list-failures":
        values, result = list_failures(args.path)
        if result.errors:
            return _print_result(result)
        print("\n".join(values))
        return 0
    if args.command == "validate-pristine":
        return _print_result(validate_pristine(args.path))
    if args.command == "compare-baseline":
        return _print_result(compare_baseline(args.pristine, args.candidate, args.candidate_sha))
    if args.command == "prepare-rehearsal":
        print(json.dumps(prepare_rehearsal(args.home, args.api_port), sort_keys=True))
        return 0
    if args.command == "validate-copied-home":
        return _print_result(validate_copied_home(args.path))
    if args.command == "validate-rehearsal":
        return _print_result(validate_rehearsal(args.path))
    if args.command == "validate-role-shas":
        return _print_result(validate_role_shas(args.repo, args.accepted_sha))
    return _print_result(validate_runbook(args.path))


if __name__ == "__main__":
    raise SystemExit(main())

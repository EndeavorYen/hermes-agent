"""Fail-closed evidence checks for a Hermes release-upgrade acceptance run."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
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
_REHEARSAL_MARKER_VERSION = "hermes-v0.20-rehearsal-v1"
_REHEARSAL_CANDIDATE_RE = re.compile(r"[0-9a-f]{40}\Z")
_REHEARSAL_ENV_KEYS = frozenset(
    {
        "ALL_PROXY",
        "API_SERVER_ENABLED",
        "API_SERVER_HOST",
        "API_SERVER_KEY",
        "API_SERVER_PORT",
        "GATEWAY_MULTIPLEX_PROFILES",
        "HERMES_SAFE_MODE",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
    }
)
_NETWORK_VALUE_SCHEMES = (
    "http://",
    "https://",
    "ws://",
    "wss://",
    "ftp://",
)
_NETWORK_ROUTE_KEYS = frozenset(
    {
        "base_url",
        "callback_url",
        "endpoint",
        "endpoint_url",
        "nas_jwks_url",
        "portal_url",
        "server_url",
        "url",
        "webhook_url",
    }
)
_PROVIDER_ROUTE_KEYS = frozenset(
    {
        "fallback_provider",
        "image_provider",
        "model_provider",
        "provider",
        "provider_name",
        "video_provider",
    }
)
_SECRET_VALUE_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "authorization",
        "key",
        "password",
        "secret",
        "token",
    }
)


@dataclass(frozen=True)
class _PreparedFile:
    path: Path
    content: bytes
    relative_path: str
    mode: int = 0o600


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


def _default_rehearsal_root() -> Path:
    return (
        Path.home()
        / ".hermes"
        / "upgrade-evidence"
        / "v2026.8.3"
        / "rehearsal"
    )


def _absolute_path(path: Path) -> Path:
    return Path(os.path.abspath(path.expanduser()))


def _project_env_paths() -> tuple[Path, ...]:
    """Return explicit project dotenv fallbacks used by Hermes entrypoints."""
    return (Path(__file__).resolve().parents[1] / ".env",)


def _resolve_rehearsal_home(
    home: Path, *, allowed_root: Path | None = None
) -> tuple[Path, Path, str]:
    """Resolve a single canonical candidate home without following links."""
    home_path = _absolute_path(home)
    root_path = _absolute_path(allowed_root or _default_rehearsal_root())
    if (
        home_path.name != "home"
        or home_path.parent.parent != root_path
        or not _REHEARSAL_CANDIDATE_RE.fullmatch(home_path.parent.name)
    ):
        raise ValueError("rehearsal home must be a disposable rehearsal home")
    if root_path.is_symlink():
        raise ValueError("rehearsal root must not be a symlink")
    if not root_path.exists() or not root_path.is_dir():
        raise ValueError("rehearsal root must be an existing real directory")
    if root_path.resolve(strict=True) != root_path:
        raise ValueError("rehearsal root path must not contain a symlink")
    for directory in (home_path.parent, home_path):
        if directory.is_symlink():
            raise ValueError("rehearsal home path must not contain a symlink")
        try:
            metadata = directory.lstat()
        except OSError as exc:
            raise ValueError(
                "rehearsal home must be an existing real directory"
            ) from exc
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("rehearsal home must be an existing real directory")
        if directory.resolve(strict=True) != directory:
            raise ValueError("rehearsal home path must not contain a symlink")
    resolved_home = home_path.resolve(strict=True)
    resolved_root = root_path.resolve(strict=True)
    if not resolved_home.is_relative_to(resolved_root):
        raise ValueError("rehearsal home must be a disposable rehearsal home")
    return resolved_home, resolved_root, home_path.parent.name


def _preflight_directory(path: Path, home: Path, *, required: bool) -> bool:
    if path.is_symlink():
        raise ValueError(f"rehearsal directory must not be a symlink: {path}")
    if not path.exists():
        if required:
            raise ValueError(f"rehearsal directory does not exist: {path}")
        return False
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise ValueError(f"rehearsal directory is unreadable: {path}") from exc
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"rehearsal path is not a directory: {path}")
    if path.resolve(strict=True) != path or not path.is_relative_to(home):
        raise ValueError(f"rehearsal directory escapes copied home: {path}")
    return True


def _preflight_file(path: Path, home: Path, *, required: bool) -> bool:
    _preflight_directory(path.parent, home, required=True)
    if path.is_symlink():
        raise ValueError(f"rehearsal file must not be a symlink: {path}")
    if not path.exists():
        if required:
            raise ValueError(f"rehearsal file does not exist: {path}")
        return False
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise ValueError(f"rehearsal file is unreadable: {path}") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"rehearsal path is not a regular file: {path}")
    if path.resolve(strict=True) != path or not path.is_relative_to(home):
        raise ValueError(f"rehearsal file escapes copied home: {path}")
    return True


def _discover_profile_directories(home: Path) -> list[Path]:
    profiles_root = home / "profiles"
    if not _preflight_directory(profiles_root, home, required=False):
        return []
    profiles: list[Path] = []
    try:
        entries = sorted(os.scandir(profiles_root), key=lambda entry: entry.name)
    except OSError as exc:
        raise ValueError("rehearsal profiles directory is unreadable") from exc
    for entry in entries:
        path = Path(entry.path)
        if entry.is_symlink():
            raise ValueError(f"rehearsal profile must not be a symlink: {path}")
        if entry.is_dir(follow_symlinks=False):
            _preflight_directory(path, home, required=True)
            profiles.append(path)
    return profiles


def _sanitize_network_tree(value: Any, *, key_name: str = "") -> Any:
    if isinstance(value, dict):
        sanitized: dict[Any, Any] = {}
        for key, child in value.items():
            normalized = re.sub(
                r"[^a-z0-9]+", "_", str(key).strip().lower()
            ).strip("_")
            is_secret_value = normalized in _SECRET_VALUE_KEYS or normalized.endswith(
                (
                    "_access_key",
                    "_api_key",
                    "_credential",
                    "_credentials",
                    "_password",
                    "_private_key",
                    "_secret",
                    "_token",
                )
            )
            if is_secret_value:
                sanitized[key] = ""
            elif normalized in _PROVIDER_ROUTE_KEYS and isinstance(child, str):
                sanitized[key] = _REHEARSAL_DISABLED_PROVIDER
            elif normalized in _NETWORK_ROUTE_KEYS and isinstance(child, str):
                sanitized[key] = ""
            else:
                sanitized[key] = _sanitize_network_tree(child, key_name=normalized)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_network_tree(child, key_name=key_name) for child in value]
    if isinstance(value, str) and value.strip().lower().startswith(_NETWORK_VALUE_SCHEMES):
        return ""
    return value


def _disabled_tree(value: Any) -> dict[str, Any]:
    block = _sanitize_network_tree(value if isinstance(value, dict) else {})
    if not isinstance(block, dict):
        block = {}

    def disable_nested_enabled(child: Any) -> None:
        if isinstance(child, dict):
            for key, nested in child.items():
                if str(key).strip().lower() == "enabled":
                    child[key] = False
                else:
                    disable_nested_enabled(nested)
        elif isinstance(child, list):
            for nested in child:
                disable_nested_enabled(nested)

    disable_nested_enabled(block)
    block["enabled"] = False
    return block


def _platform_block(value: Any, *, enabled: bool, api_port: int, api_key: str) -> dict[str, Any]:
    if enabled:
        return {
            "enabled": True,
            "extra": {
                "host": _REHEARSAL_LOOPBACK_HOST,
                "key": api_key,
                "port": api_port,
            },
            "gateway_restart_notification": False,
            "host": _REHEARSAL_LOOPBACK_HOST,
            "key": api_key,
            "port": api_port,
        }
    block = _disabled_tree(value)
    block["gateway_restart_notification"] = False
    for key in ("host", "hostname"):
        if key in block:
            block[key] = ""
    if "port" in block:
        block["port"] = 0
    return block


def _sanitize_config(loaded: dict[str, Any], api_port: int, api_key: str) -> dict[str, Any]:
    config = _sanitize_network_tree(copy.deepcopy(loaded))
    if not isinstance(config, dict):
        config = {}
    platform_names = _known_gateway_platforms()
    platform_names.add("api_server")

    existing_platforms = config.get("platforms")
    if not isinstance(existing_platforms, dict):
        existing_platforms = {}
    all_platforms = platform_names | {str(name) for name in existing_platforms}
    config["platforms"] = {
        name: _platform_block(
            existing_platforms.get(name),
            enabled=name == "api_server",
            api_port=api_port,
            api_key=api_key,
        )
        for name in sorted(all_platforms)
    }

    gateway = config.get("gateway")
    if not isinstance(gateway, dict):
        gateway = {}
    gateway["multiplex_profiles"] = False
    gateway_platforms = gateway.get("platforms")
    if not isinstance(gateway_platforms, dict):
        gateway_platforms = {}
    gateway_platform_names = platform_names | {
        str(name) for name in gateway_platforms
    }
    gateway["platforms"] = {
        name: _platform_block(
            gateway_platforms.get(name),
            enabled=name == "api_server",
            api_port=api_port,
            api_key=api_key,
        )
        for name in sorted(gateway_platform_names)
    }
    for name in platform_names:
        if name in gateway or name == "api_server":
            gateway[name] = _platform_block(
                gateway.get(name),
                enabled=name == "api_server",
                api_port=api_port,
                api_key=api_key,
            )
        if name in config or name == "api_server":
            config[name] = _platform_block(
                config.get(name),
                enabled=name == "api_server",
                api_port=api_port,
                api_key=api_key,
            )
    config["gateway"] = gateway
    config["multiplex_profiles"] = False

    providers = config.get("providers")
    if not isinstance(providers, dict):
        providers = {}
    config["providers"] = {
        str(name): _disabled_tree(provider) for name, provider in providers.items()
    }
    config["providers"][_REHEARSAL_DISABLED_PROVIDER] = {"enabled": False}
    custom_providers = config.get("custom_providers")
    config["custom_providers"] = (
        [_disabled_tree(provider) for provider in custom_providers]
        if isinstance(custom_providers, list)
        else []
    )
    if "provider_profiles" in config:
        config["provider_profiles"] = _disabled_tree(config["provider_profiles"])

    model = config.get("model")
    if isinstance(model, str):
        model = {"default": model}
    if not isinstance(model, dict):
        model = {}
    model["provider"] = _REHEARSAL_DISABLED_PROVIDER
    config["model"] = model
    for section_name in ("fallback_model", "image_gen", "video_gen"):
        raw_section = config.get(section_name)
        if isinstance(raw_section, str):
            section: dict[str, Any] = {"model": raw_section}
        elif isinstance(raw_section, dict):
            section = raw_section
        else:
            section = {}
        section["enabled"] = False
        section["provider"] = _REHEARSAL_DISABLED_PROVIDER
        config[section_name] = section
    for section_name in ("media", "story_video", "visual"):
        config[section_name] = _disabled_tree(config.get(section_name))

    config["hooks"] = {"outbound": []}
    if "outbound_webhooks" in config:
        config["outbound_webhooks"] = []

    cron = config.get("cron")
    if not isinstance(cron, dict):
        cron = {}
    cron["enabled"] = False
    cron["provider"] = ""
    cron["model_provider"] = _REHEARSAL_DISABLED_PROVIDER
    chronos = cron.get("chronos")
    if not isinstance(chronos, dict):
        chronos = {}
    for key in ("portal_url", "callback_url", "nas_jwks_url"):
        chronos[key] = ""
    chronos["enabled"] = False
    cron["chronos"] = chronos
    config["cron"] = cron

    for section_name in ("model_catalog", "monitoring", "proxy", "telemetry"):
        config[section_name] = _disabled_tree(config.get(section_name))
    kanban = config.get("kanban")
    if not isinstance(kanban, dict):
        kanban = {}
    kanban["dispatch_in_gateway"] = False
    kanban["enabled"] = False
    config["kanban"] = kanban
    config["secrets"] = _disabled_tree(config.get("secrets"))
    security = config.get("security")
    if not isinstance(security, dict):
        security = {}
    security["allow_lazy_installs"] = False
    config["security"] = security
    mcp = config.get("mcp")
    if not isinstance(mcp, dict):
        mcp = {}
    mcp["auto_reload_on_config_change"] = False
    config["mcp"] = mcp
    mcp_servers = config.get("mcp_servers")
    if not isinstance(mcp_servers, dict):
        mcp_servers = {}
    config["mcp_servers"] = {
        str(name): _disabled_tree(server)
        for name, server in mcp_servers.items()
    }
    network = config.get("network")
    if not isinstance(network, dict):
        network = {}
    network["allow_external"] = False
    network["offline"] = True
    config["network"] = network
    updates = config.get("updates")
    if not isinstance(updates, dict):
        updates = {}
    updates.update({"auto_update": False, "check_on_start": False, "enabled": False})
    config["updates"] = updates
    return config


def _read_config_mapping(path: Path) -> dict[str, Any]:
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"rehearsal config is unreadable: {path}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"rehearsal config must be a mapping: {path}")
    return loaded


def _read_jobs(path: Path) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"rehearsal jobs file is unreadable: {path}") from exc
    jobs = data if isinstance(data, list) else data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not all(isinstance(job, dict) for job in jobs):
        raise ValueError(f"rehearsal jobs file has no valid jobs list: {path}")
    return data


def _pause_jobs(data: Any) -> tuple[Any, int]:
    jobs = data if isinstance(data, list) else data["jobs"]
    for job in jobs:
        job["enabled"] = False
        job["state"] = "paused"
    return data, len(jobs)


def _safe_env_values(api_port: int, api_key: str) -> dict[str, str]:
    return {
        "ALL_PROXY": _REHEARSAL_SINK_PROXY,
        "API_SERVER_ENABLED": "true",
        "API_SERVER_HOST": _REHEARSAL_LOOPBACK_HOST,
        "API_SERVER_KEY": api_key,
        "API_SERVER_PORT": str(api_port),
        "GATEWAY_MULTIPLEX_PROFILES": "false",
        "HERMES_SAFE_MODE": "1",
        "HTTPS_PROXY": _REHEARSAL_SINK_PROXY,
        "HTTP_PROXY": _REHEARSAL_SINK_PROXY,
        "NO_PROXY": "127.0.0.1,localhost,::1",
    }


def _safe_env_bytes(api_port: int, api_key: str) -> bytes:
    values = _safe_env_values(api_port, api_key)
    lines = [
        "# Generated for disposable offline rehearsal; copied secrets removed.",
        *(f"{key}={values[key]}" for key in sorted(values)),
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def _safe_op_env_bytes() -> bytes:
    return b"# Disposable rehearsal: external secret bootstrap disabled.\n"


def _relative_to_home(path: Path, home: Path) -> str:
    return path.relative_to(home).as_posix()


def _collect_prepared_files(
    home: Path, api_port: int, api_key: str
) -> tuple[list[_PreparedFile], int, list[Path]]:
    profiles = _discover_profile_directories(home)
    roots = [home, *profiles]
    config_paths = [root / "config.yaml" for root in roots]
    env_paths = [path for root in roots for path in (root / ".env", root / ".op.env")]
    jobs_paths: list[Path] = []
    for root in roots:
        cron_dir = root / "cron"
        if _preflight_directory(cron_dir, home, required=False):
            jobs_path = cron_dir / "jobs.json"
            if _preflight_file(jobs_path, home, required=False):
                jobs_paths.append(jobs_path)

    if not _preflight_file(config_paths[0], home, required=True):
        raise ValueError("rehearsal root config is required")
    for path in config_paths[1:]:
        _preflight_file(path, home, required=False)
    for path in env_paths:
        _preflight_file(path, home, required=False)
    marker_path = home / "rehearsal.json"
    if _preflight_file(marker_path, home, required=False):
        raise ValueError("rehearsal home is already prepared; restore a fresh copy")
    pending_paths = [
        home / ".update_pending.json",
        home / ".update_pending.claimed.json",
    ]
    for path in pending_paths:
        if _preflight_file(path, home, required=False):
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"rehearsal pending-update file is unreadable: {path}") from exc

    loaded_configs = [
        _read_config_mapping(path) if path.exists() else {} for path in config_paths
    ]
    loaded_jobs = [(path, _read_jobs(path)) for path in jobs_paths]

    prepared: list[_PreparedFile] = []
    for path, loaded in zip(config_paths, loaded_configs, strict=True):
        content = yaml.safe_dump(
            _sanitize_config(loaded, api_port, api_key),
            sort_keys=False,
            allow_unicode=True,
        ).encode("utf-8")
        prepared.append(
            _PreparedFile(path, content, _relative_to_home(path, home))
        )
    safe_env = _safe_env_bytes(api_port, api_key)
    safe_op_env = _safe_op_env_bytes()
    for root in roots:
        for path, content in (
            (root / ".env", safe_env),
            (root / ".op.env", safe_op_env),
        ):
            prepared.append(
                _PreparedFile(path, content, _relative_to_home(path, home))
            )
    paused_jobs = 0
    for path, data in loaded_jobs:
        paused, count = _pause_jobs(data)
        paused_jobs += count
        content = (json.dumps(paused, ensure_ascii=False, indent=2) + "\n").encode(
            "utf-8"
        )
        prepared.append(
            _PreparedFile(path, content, _relative_to_home(path, home))
        )
    prepared.sort(key=lambda item: item.relative_path)
    return prepared, paused_jobs, [path for path in pending_paths if path.exists()]


def _atomic_write(path: Path, content: bytes, *, mode: int) -> None:
    fd, temporary_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.rehearsal-", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(directory_fd)
        except OSError:
            pass
        finally:
            os.close(directory_fd)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def prepare_rehearsal(
    home: Path, api_port: int, *, allowed_root: Path | None = None
) -> dict[str, Any]:
    """Make an existing copied home fail closed before any candidate launch."""
    if not 1 <= api_port <= 65535:
        raise ValueError("rehearsal API port must be between 1 and 65535")
    home, _root, candidate_sha = _resolve_rehearsal_home(
        home, allowed_root=allowed_root
    )
    if any(path.exists() or path.is_symlink() for path in _project_env_paths()):
        raise ValueError("rehearsal project environment fallback must be absent")
    api_key = secrets.token_urlsafe(32)
    prepared, paused_jobs, pending_paths = _collect_prepared_files(
        home, api_port, api_key
    )
    marker_path = home / "rehearsal.json"
    try:
        for pending_path in pending_paths:
            pending_path.unlink()
        for item in prepared:
            _atomic_write(item.path, item.content, mode=item.mode)
        result = {"api_port": api_port, "home": str(home), "isolated_home": True}
        marker = {
            **result,
            "api_host": _REHEARSAL_LOOPBACK_HOST,
            "api_key_sha256": hashlib.sha256(api_key.encode("utf-8")).hexdigest(),
            "candidate_sha": candidate_sha,
            "copied_secrets_removed": True,
            "marker_version": _REHEARSAL_MARKER_VERSION,
            "network_isolation": "loopback_api_only",
            "paused_job_count": paused_jobs,
            "prepared_config_count": sum(
                item.relative_path.endswith("config.yaml") for item in prepared
            ),
            "safe_mode": True,
            "sanitized_files": {
                item.relative_path: hashlib.sha256(item.content).hexdigest()
                for item in prepared
            },
        }
        _atomic_write(
            marker_path,
            (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8"),
            mode=0o600,
        )
    except BaseException:
        try:
            marker_path.unlink()
        except OSError:
            pass
        raise
    return result


def _parse_env_file(path: Path) -> dict[str, str] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        if "=" not in line:
            return None
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in values:
            return None
        values[key] = value
    return values


def _read_json_mapping(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _validate_prepared_home(
    home: Path, candidate_sha: str
) -> tuple[list[str], dict[str, Any] | None]:
    if any(path.exists() or path.is_symlink() for path in _project_env_paths()):
        return ["copied-home: project environment fallback is present"], None
    marker_path = home / "rehearsal.json"
    try:
        marker_exists = _preflight_file(marker_path, home, required=False)
    except ValueError:
        return ["copied-home: unsafe rehearsal.json path"], None
    if not marker_exists:
        return ["copied-home: missing rehearsal.json"], None
    marker = _read_json_mapping(marker_path)
    if marker is None:
        return ["copied-home: malformed rehearsal.json"], None
    if marker_path.stat().st_mode & 0o777 != 0o600:
        return ["copied-home: unsafe rehearsal.json permissions"], None
    api_port = marker.get("api_port")
    if (
        marker.get("marker_version") != _REHEARSAL_MARKER_VERSION
        or marker.get("home") != str(home)
        or marker.get("candidate_sha") != candidate_sha
        or marker.get("isolated_home") is not True
        or marker.get("api_host") != _REHEARSAL_LOOPBACK_HOST
        or not isinstance(api_port, int)
        or not 1 <= api_port <= 65535
        or marker.get("safe_mode") is not True
        or marker.get("network_isolation") != "loopback_api_only"
        or marker.get("copied_secrets_removed") is not True
    ):
        return ["copied-home: invalid rehearsal marker contract"], None

    try:
        profiles = _discover_profile_directories(home)
    except ValueError:
        return ["copied-home: unsafe profile path"], None
    roots = [home, *profiles]
    config_paths = [root / "config.yaml" for root in roots]
    env_paths = [root / ".env" for root in roots]
    op_env_paths = [root / ".op.env" for root in roots]
    jobs_paths: list[Path] = []
    for root in roots:
        cron_dir = root / "cron"
        try:
            has_cron = _preflight_directory(cron_dir, home, required=False)
        except ValueError:
            return ["copied-home: unsafe cron path"], None
        if has_cron:
            jobs_path = cron_dir / "jobs.json"
            try:
                if _preflight_file(jobs_path, home, required=False):
                    jobs_paths.append(jobs_path)
            except ValueError:
                return ["copied-home: unsafe jobs path"], None

    expected_paths = [*config_paths, *env_paths, *op_env_paths, *jobs_paths]
    expected_relatives = {
        _relative_to_home(path, home) for path in expected_paths
    }
    sanitized_files = marker.get("sanitized_files")
    if not isinstance(sanitized_files, dict) or not all(
        isinstance(path, str) and isinstance(digest, str)
        for path, digest in sanitized_files.items()
    ):
        return ["copied-home: malformed sanitized file manifest"], None
    if set(sanitized_files) != expected_relatives:
        return ["copied-home: sanitized file manifest does not match copied home"], None

    for path in expected_paths:
        relative = _relative_to_home(path, home)
        try:
            exists = _preflight_file(path, home, required=False)
        except ValueError:
            return [f"copied-home: unsafe sanitized file: {relative}"], None
        if not exists:
            return [f"copied-home: sanitized file missing: {relative}"], None
        if path.stat().st_mode & 0o777 != 0o600:
            return [f"copied-home: unsafe sanitized file permissions: {relative}"], None
        if hashlib.sha256(path.read_bytes()).hexdigest() != sanitized_files[relative]:
            return [f"copied-home: sanitized file hash mismatch: {relative}"], None

    root_env = _parse_env_file(home / ".env")
    if root_env is None or set(root_env) != _REHEARSAL_ENV_KEYS:
        return ["copied-home: unsafe environment file: .env"], None
    api_key = root_env.get("API_SERVER_KEY", "")
    if (
        len(api_key) < 32
        or hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        != marker.get("api_key_sha256")
    ):
        return ["copied-home: invalid local API credential marker"], None
    expected_env = _safe_env_values(api_port, api_key)
    for path in env_paths:
        if _parse_env_file(path) != expected_env:
            return [
                f"copied-home: unsafe environment file: {_relative_to_home(path, home)}"
            ], None
    for path in op_env_paths:
        if _parse_env_file(path) != {}:
            return [
                f"copied-home: unsafe environment file: {_relative_to_home(path, home)}"
            ], None

    for path in config_paths:
        relative = _relative_to_home(path, home)
        try:
            config = _read_config_mapping(path)
        except ValueError:
            return [f"copied-home: malformed sanitized config: {relative}"], None
        if _sanitize_config(config, api_port, api_key) != config:
            return [f"copied-home: unsafe sanitized config: {relative}"], None
    paused_job_count = 0
    for path in jobs_paths:
        relative = _relative_to_home(path, home)
        try:
            jobs = _read_jobs(path)
        except ValueError:
            return [f"copied-home: malformed sanitized jobs: {relative}"], None
        expected_jobs, count = _pause_jobs(copy.deepcopy(jobs))
        paused_job_count += count
        if expected_jobs != jobs:
            return [f"copied-home: unsafe sanitized jobs: {relative}"], None
    if marker.get("prepared_config_count") != len(config_paths):
        return ["copied-home: prepared config count mismatch"], None
    if marker.get("paused_job_count") != paused_job_count:
        return ["copied-home: paused job count mismatch"], None
    for pending_name in (".update_pending.json", ".update_pending.claimed.json"):
        if (home / pending_name).exists() or (home / pending_name).is_symlink():
            return ["copied-home: pending update marker remains"], None
    return [], marker


def _resolve_evidence_path(home: Path, relative: str) -> Path | None:
    raw = Path(relative)
    if raw.is_absolute() or ".." in raw.parts:
        return None
    path = home / raw
    try:
        if not _preflight_file(path, home, required=True):
            return None
    except ValueError:
        return None
    return path


def validate_copied_home(
    home: Path, *, allowed_root: Path | None = None
) -> ValidationResult:
    try:
        home, _root, path_candidate_sha = _resolve_rehearsal_home(
            home, allowed_root=allowed_root
        )
    except ValueError:
        return ValidationResult(["copied-home: invalid rehearsal home"])
    preparation_errors, rehearsal_marker = _validate_prepared_home(
        home, path_candidate_sha
    )
    if preparation_errors:
        return ValidationResult(preparation_errors)
    assert rehearsal_marker is not None

    marker = home / "copied-home.json"
    try:
        marker_exists = _preflight_file(marker, home, required=False)
    except ValueError:
        return ValidationResult(["copied-home: unsafe copied-home.json path"])
    if not marker_exists:
        return ValidationResult(["copied-home: missing copied-home.json"])
    data = _read_json_mapping(marker)
    if data is None:
        return ValidationResult(["copied-home: malformed copied-home.json"])
    for key in ("source_config", "destination_config", "migration_output"):
        if not isinstance(data.get(key), str) or not data[key]:
            return ValidationResult([f"copied-home: missing {key}"])
    candidate_sha = data.get("candidate_sha")
    if not isinstance(candidate_sha, str) or not candidate_sha:
        return ValidationResult(["copied-home: missing candidate_sha"])
    if candidate_sha != path_candidate_sha or candidate_sha != rehearsal_marker.get(
        "candidate_sha"
    ):
        return ValidationResult(["copied-home: candidate_sha does not match rehearsal home"])

    evidence_paths = [
        _resolve_evidence_path(home, data[key])
        for key in ("source_config", "destination_config", "migration_output")
    ]
    if any(path is None for path in evidence_paths):
        return ValidationResult(["copied-home: malformed config evidence"])
    source = _read_json_mapping(evidence_paths[0])  # type: ignore[arg-type]
    destination = _read_json_mapping(evidence_paths[1])  # type: ignore[arg-type]
    migration = _read_json_mapping(evidence_paths[2])  # type: ignore[arg-type]
    if not all(isinstance(item, dict) for item in (source, destination, migration)):
        return ValidationResult(["copied-home: malformed config evidence"])
    assert source is not None and destination is not None and migration is not None

    errors: list[str] = []
    if source.get("schema_version") != 23:
        errors.append("copied-home: source schema_version is not 23")
    source_delegation = source.get("delegation")
    if not isinstance(source_delegation, dict) or source_delegation.get(
        "max_async_children"
    ) != 3:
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
        try:
            prepared = prepare_rehearsal(args.home, args.api_port)
        except (OSError, UnicodeError, ValueError):
            print("prepare-rehearsal: refused unsafe or malformed home")
            return 1
        print(json.dumps(prepared, sort_keys=True))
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

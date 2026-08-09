import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import scripts.hermes_upgrade_acceptance as acceptance
from scripts.hermes_upgrade_acceptance import (
    compare_baseline,
    parse_test_log,
    prepare_rehearsal,
    main as acceptance_main,
    validate_copied_home,
    validate_pristine,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
DIRECT_ACCEPTANCE_SCRIPT = REPO_ROOT / "scripts" / "hermes_upgrade_acceptance.py"
TEST_CANDIDATE_SHA = "a" * 40


def _rehearsal_home(tmp_path):
    allowed_root = tmp_path / "upgrade-evidence" / "rehearsal"
    home = allowed_root / TEST_CANDIDATE_SHA / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("{}\n", encoding="utf-8")
    return allowed_root, home


def _prepare_test_home(allowed_root, home, api_port=19091):
    return prepare_rehearsal(home, api_port, allowed_root=allowed_root)


def _write_migration_evidence(
    home,
    *,
    source_delegation=None,
    destination_delegation=None,
    migration_sha=TEST_CANDIDATE_SHA,
):
    if source_delegation is None:
        source_delegation = {
            "max_async_children": 3,
            "max_concurrent_children": 3,
        }
    if destination_delegation is None:
        destination_delegation = {"max_concurrent_children": 3}
    (home / "before.json").write_text(
        json.dumps({"schema_version": 23, "delegation": source_delegation})
    )
    (home / "after.json").write_text(
        json.dumps({"schema_version": 33, "delegation": destination_delegation})
    )
    (home / "migration.json").write_text(
        json.dumps(
            {"candidate_sha": migration_sha, "migration_status": "passed"}
        )
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": TEST_CANDIDATE_SHA,
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )


def _rehash_marker_file(home, relative_path):
    marker_path = home / "rehearsal.json"
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["sanitized_files"][relative_path] = hashlib.sha256(
        (home / relative_path).read_bytes()
    ).hexdigest()
    marker_path.write_text(json.dumps(marker, sort_keys=True) + "\n", encoding="utf-8")


def _markdown_baseline(*, include_candidate_rule=True, wrap_candidate_rule=False):
    candidate_rule = (
        "## Candidate comparison rule\n\n"
        "A candidate must preserve the same normalized fingerprint"
        + (" and\nclassification; " if wrap_candidate_rule else " and classification; ")
        + "any new node ID is a regression.\n"
        if include_candidate_rule
        else ""
    )
    return (
        "# Pristine v0.20.0 macOS baseline\n\n"
        "Exact tag `3c27eb6234bf91b8ceee9e9071591b31e9b148cb`.\n\n"
        "## Environment and command\n\n"
        "- Platform: macOS test host.\n"
        "- Install command: `uv sync --extra dev --frozen`.\n"
        "- Full-suite command: `scripts/run_tests.sh -j 8`.\n\n"
        "## Totals\n\n"
        "The run covered 1 test files, 1 passed tests, and 1 failed tests. "
        "The 1 rows below reproduced.\n\n"
        "| Reproducible test | Normalized assertion fingerprint | Classification |\n"
        "| --- | --- | --- |\n"
        "| `tests/example.py::test_contract` | expected literal mismatch | provider contract |\n\n"
        f"{candidate_rule}"
    )


def _evidence(path, *, sha="candidate", failures=None, exit_code=0):
    path.write_text(
        json.dumps(
            {
                "candidate_sha": sha,
                "exit_code": exit_code,
                "failures": failures or [],
            }
        )
    )


def test_parse_test_log_records_candidate_sha_and_failures(tmp_path):
    log = tmp_path / "pytest.log"
    exit_code = tmp_path / "exit-code"
    evidence = tmp_path / "candidate.json"
    log.write_text("FAILED tests/agent/test_turn.py::test_redirect - AssertionError\n")
    exit_code.write_text("1\n")

    result = parse_test_log(log, exit_code, "candidate", evidence)

    assert result == {
        "candidate_sha": "candidate",
        "exit_code": 1,
        "failures": ["tests/agent/test_turn.py::test_redirect"],
    }
    assert json.loads(evidence.read_text()) == result


def test_compare_baseline_rejects_failure_not_in_pristine(tmp_path):
    pristine = tmp_path / "pristine.json"
    candidate = tmp_path / "candidate.json"
    _evidence(pristine, sha="base", failures=["tests/known.py::test_flake"], exit_code=1)
    _evidence(
        candidate,
        failures=["tests/known.py::test_flake", "tests/new.py::test_regression"],
        exit_code=1,
    )

    assert compare_baseline(pristine, candidate, "candidate").errors == [
        "candidate: failure not in pristine baseline: tests/new.py::test_regression"
    ]


def test_acceptance_rejects_missing_or_stale_candidate_evidence(tmp_path):
    evidence = tmp_path / "evidence.json"
    _evidence(evidence, sha="older")

    assert validate_pristine(evidence, candidate_sha="candidate").errors == [
        "pristine: candidate_sha 'older' does not match 'candidate'"
    ]


def test_prepare_rehearsal_marks_isolated_home_and_copied_home_gate(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)

    result = _prepare_test_home(allowed_root, home, 9432)

    assert result == {
        "api_port": 9432,
        "home": str(home),
        "isolated_home": True,
    }
    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: missing copied-home.json"
    ]
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "source_schema_version": 23,
                "target_schema_version": 33,
                "migration_status": "passed",
            }
        )
    )
    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: missing source_config"
    ]

    (home / "before.json").write_text(
        json.dumps(
            {
                "schema_version": 23,
                "delegation": {"max_async_children": 3, "max_concurrent_children": 3},
            }
        )
    )
    (home / "after.json").write_text(
        json.dumps(
            {
                "schema_version": 33,
                "delegation": {"max_concurrent_children": 3},
            }
        )
    )
    (home / "migration.json").write_text(
        json.dumps(
            {
                "candidate_sha": TEST_CANDIDATE_SHA,
                "migration_status": "passed",
            }
        )
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": TEST_CANDIDATE_SHA,
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )
    assert validate_copied_home(home, allowed_root=allowed_root).errors == []


def test_prepare_rehearsal_disables_copied_network_and_provider_paths(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    profile = home / "profiles" / "coder"
    cron_dir = home / "cron"
    profile.mkdir(parents=True)
    cron_dir.mkdir()
    copied_config = {
        "model": {"provider": "openrouter", "default": "model-a"},
        "fallback_model": {"provider": "anthropic", "model": "model-b"},
        "providers": {
            "openrouter": {"enabled": True, "base_url": "https://provider.invalid"},
            "anthropic": {"enabled": True},
        },
        "custom_providers": [
            {
                "name": "copied-provider",
                "base_url": "https://custom-provider.invalid",
                "api_key": "embedded-provider-secret",
            }
        ],
        "mcp": {"auto_reload_on_config_change": True},
        "mcp_servers": {
            "copied-remote": {
                "enabled": True,
                "url": "https://mcp.invalid/sse",
            },
            "copied-local": {"command": "unsafe-command", "enabled": True},
        },
        "platforms": {
            "slack": {"enabled": True},
            "api_server": {"enabled": True, "host": "0.0.0.0", "port": 9999},
        },
        "gateway": {
            "multiplex_profiles": True,
            "platforms": {"telegram": {"enabled": True}},
            "webhook": {"enabled": True},
        },
        "slack": {"enabled": True, "bot_token": "embedded-slack-secret"},
        "hooks": {
            "outbound": [
                {"url": "https://listener.invalid/events", "events": ["on_session_end"]}
            ]
        },
        "image_gen": {"provider": "xai", "model": "image-model"},
        "video_gen": {"provider": "xai", "model": "video-model"},
        "monitoring": {
            "gateway_health_export": {"enabled": True},
            "export": {
                "otlp": {
                    "enabled": True,
                    "endpoint": "https://telemetry.invalid",
                }
            },
        },
        "secrets": {
            "bitwarden": {
                "enabled": True,
                "encrypted_cache": {"enabled": True},
            }
        },
        "proxy": {"enabled": True},
        "cron": {
            "provider": "chronos",
            "model_provider": "openrouter",
            "chronos": {
                "portal_url": "https://portal.invalid",
                "callback_url": "https://callback.invalid",
                "nas_jwks_url": "https://jwks.invalid",
            },
        },
    }
    (home / "config.yaml").write_text(yaml.safe_dump(copied_config), encoding="utf-8")
    (profile / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "model": {"provider": "openai-codex"},
                "platforms": {"discord": {"enabled": True}},
            }
        ),
        encoding="utf-8",
    )
    (home / ".env").write_text(
        "SLACK_BOT_TOKEN=copied-secret\nOPENROUTER_API_KEY=copied-provider-secret\n",
        encoding="utf-8",
    )
    (cron_dir / "jobs.json").write_text(
        json.dumps({"jobs": [{"id": "copied-job", "enabled": True}]}) + "\n",
        encoding="utf-8",
    )

    (home / ".op.env").write_text(
        "OP_SERVICE_ACCOUNT_TOKEN=copied-op-secret\n", encoding="utf-8"
    )
    (profile / ".env").write_text(
        "ANTHROPIC_API_KEY=copied-profile-secret\n", encoding="utf-8"
    )
    (profile / ".op.env").write_text(
        "OP_SERVICE_ACCOUNT_TOKEN=copied-profile-op-secret\n", encoding="utf-8"
    )

    _prepare_test_home(allowed_root, home, 19091)

    prepared = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    prepared_profile = yaml.safe_load(
        (profile / "config.yaml").read_text(encoding="utf-8")
    )
    assert prepared["platforms"]["slack"]["enabled"] is False
    assert prepared["platforms"]["api_server"]["enabled"] is True
    assert prepared["platforms"]["api_server"]["host"] == "127.0.0.1"
    assert prepared["platforms"]["api_server"]["port"] == 19091
    assert prepared["gateway"]["platforms"]["telegram"]["enabled"] is False
    assert prepared["gateway"]["webhook"]["enabled"] is False
    assert prepared["gateway"]["multiplex_profiles"] is False
    assert prepared["slack"]["enabled"] is False
    assert "embedded-slack-secret" not in yaml.safe_dump(prepared)
    assert prepared["model"]["provider"] == "rehearsal-disabled"
    assert prepared["fallback_model"]["provider"] == "rehearsal-disabled"
    assert prepared["image_gen"]["provider"] == "rehearsal-disabled"
    assert prepared["video_gen"]["provider"] == "rehearsal-disabled"
    assert prepared["monitoring"]["gateway_health_export"]["enabled"] is False
    assert prepared["monitoring"]["export"]["otlp"]["enabled"] is False
    assert prepared["secrets"]["bitwarden"]["enabled"] is False
    assert (
        prepared["secrets"]["bitwarden"]["encrypted_cache"]["enabled"] is False
    )
    assert prepared["proxy"]["enabled"] is False
    assert all(not block["enabled"] for block in prepared["providers"].values())
    assert prepared["providers"]["rehearsal-disabled"]["enabled"] is False
    assert prepared["custom_providers"][0]["name"] == "copied-provider"
    assert prepared["custom_providers"][0]["enabled"] is False
    assert prepared["custom_providers"][0]["base_url"] == ""
    assert prepared["custom_providers"][0]["api_key"] == ""
    assert set(prepared["mcp_servers"]) == {"copied-local", "copied-remote"}
    assert all(
        server["enabled"] is False for server in prepared["mcp_servers"].values()
    )
    assert prepared["mcp_servers"]["copied-remote"]["url"] == ""
    assert prepared["mcp"]["auto_reload_on_config_change"] is False
    assert prepared["hooks"]["outbound"] == []
    assert prepared["cron"]["provider"] == ""
    assert prepared["cron"]["model_provider"] == "rehearsal-disabled"
    assert prepared["cron"]["chronos"]["portal_url"] == ""
    assert prepared["cron"]["chronos"]["callback_url"] == ""
    assert prepared["cron"]["chronos"]["nas_jwks_url"] == ""
    assert prepared_profile["platforms"]["discord"]["enabled"] is False
    assert prepared_profile["model"]["provider"] == "rehearsal-disabled"
    prepared_env = (home / ".env").read_text(encoding="utf-8")
    assert "copied-secret" not in prepared_env
    assert "copied-provider-secret" not in prepared_env
    assert "API_SERVER_KEY=" in prepared_env
    assert "HERMES_SAFE_MODE=1" in prepared_env
    assert "copied-op-secret" not in (home / ".op.env").read_text(encoding="utf-8")
    assert "copied-profile-secret" not in (profile / ".env").read_text(
        encoding="utf-8"
    )
    assert "copied-profile-op-secret" not in (profile / ".op.env").read_text(
        encoding="utf-8"
    )
    for env_path in (
        home / ".env",
        home / ".op.env",
        profile / ".env",
        profile / ".op.env",
    ):
        assert env_path.stat().st_mode & 0o777 == 0o600
    jobs = json.loads((cron_dir / "jobs.json").read_text(encoding="utf-8"))["jobs"]
    assert jobs == [{"id": "copied-job", "enabled": False, "state": "paused"}]


def test_prepare_rehearsal_default_accepts_only_canonical_candidate_home(
    tmp_path, monkeypatch, capsys
):
    user_home = tmp_path / "user"
    rehearsal_root = (
        user_home
        / ".hermes"
        / "upgrade-evidence"
        / "v2026.8.3"
        / "rehearsal"
    )
    home = rehearsal_root / TEST_CANDIDATE_SHA / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(user_home))

    exit_code = acceptance_main(
        ["prepare-rehearsal", "--home", str(home), "--api-port", "19091"]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output == {
        "api_port": 19091,
        "home": str(home),
        "isolated_home": True,
    }
    assert "key" not in output


def test_prepare_rehearsal_rejects_live_home_without_writes(tmp_path, monkeypatch):
    user_home = tmp_path / "user"
    live_home = user_home / ".hermes"
    live_home.mkdir(parents=True)
    config = live_home / "config.yaml"
    config.write_bytes(b"live: unchanged\n")
    monkeypatch.setenv("HOME", str(user_home))

    with pytest.raises(ValueError, match="disposable rehearsal home"):
        prepare_rehearsal(live_home, 19091)

    assert config.read_bytes() == b"live: unchanged\n"
    assert sorted(path.name for path in live_home.iterdir()) == ["config.yaml"]


def test_prepare_rehearsal_cli_normalizes_boundary_refusal(
    tmp_path, monkeypatch, capsys
):
    user_home = tmp_path / "user"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "config.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(user_home))

    exit_code = acceptance_main(
        ["prepare-rehearsal", "--home", str(outside), "--api-port", "19091"]
    )

    assert exit_code == 1
    assert (
        capsys.readouterr().out
        == "prepare-rehearsal: refused unsafe or malformed home\n"
    )


def test_prepare_rehearsal_rejects_loaded_project_env_before_any_write(
    tmp_path, monkeypatch
):
    allowed_root, home = _rehearsal_home(tmp_path)
    project_env = tmp_path / "project.env"
    project_env.write_text("OPENAI_API_KEY=project-secret\n", encoding="utf-8")
    root_config = (home / "config.yaml").read_bytes()
    monkeypatch.setattr(
        acceptance, "_project_env_paths", lambda: (project_env,), raising=False
    )

    with pytest.raises(ValueError, match="project environment fallback"):
        _prepare_test_home(allowed_root, home)

    assert (home / "config.yaml").read_bytes() == root_config
    assert not (home / "rehearsal.json").exists()
    assert not (home / ".env").exists()


def test_prepare_rehearsal_rejects_missing_or_outside_home_without_creation(tmp_path):
    allowed_root = tmp_path / "rehearsal"
    allowed_root.mkdir()
    missing = allowed_root / TEST_CANDIDATE_SHA / "home"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "config.yaml").write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="existing real directory"):
        prepare_rehearsal(missing, 19091, allowed_root=allowed_root)
    with pytest.raises(ValueError, match="disposable rehearsal home"):
        prepare_rehearsal(outside, 19091, allowed_root=allowed_root)

    assert not missing.exists()
    assert sorted(path.name for path in outside.iterdir()) == ["config.yaml"]


def test_prepare_rehearsal_rejects_home_symlink_escape_without_writes(tmp_path):
    allowed_root = tmp_path / "rehearsal"
    candidate_root = allowed_root / TEST_CANDIDATE_SHA
    external = tmp_path / "external-home"
    candidate_root.mkdir(parents=True)
    external.mkdir()
    external_config = external / "config.yaml"
    external_config.write_bytes(b"external: unchanged\n")
    (candidate_root / "home").symlink_to(external, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        prepare_rehearsal(
            candidate_root / "home", 19091, allowed_root=allowed_root
        )

    assert external_config.read_bytes() == b"external: unchanged\n"
    assert not (external / "rehearsal.json").exists()


def test_prepare_rehearsal_rejects_profiles_symlink_escape_without_writes(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    external_profiles = tmp_path / "external-profiles"
    external_profile = external_profiles / "coder"
    external_profile.mkdir(parents=True)
    external_config = external_profile / "config.yaml"
    external_config.write_bytes(b"external: unchanged\n")
    (home / "profiles").symlink_to(external_profiles, target_is_directory=True)
    root_config = (home / "config.yaml").read_bytes()

    with pytest.raises(ValueError, match="symlink"):
        _prepare_test_home(allowed_root, home)

    assert (home / "config.yaml").read_bytes() == root_config
    assert external_config.read_bytes() == b"external: unchanged\n"
    assert not (home / "rehearsal.json").exists()


@pytest.mark.parametrize(
    "relative_path",
    ["config.yaml", ".env", ".op.env", "cron/jobs.json"],
)
def test_prepare_rehearsal_rejects_profile_file_symlink_before_any_write(
    tmp_path, relative_path
):
    allowed_root, home = _rehearsal_home(tmp_path)
    profile = home / "profiles" / "coder"
    target = tmp_path / f"external-{relative_path.replace('/', '-')}"
    target.write_bytes(b"external-secret-or-config\n")
    link = profile / relative_path
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    root_config = (home / "config.yaml").read_bytes()

    with pytest.raises(ValueError, match="symlink"):
        _prepare_test_home(allowed_root, home)

    assert (home / "config.yaml").read_bytes() == root_config
    assert target.read_bytes() == b"external-secret-or-config\n"
    assert not (home / "rehearsal.json").exists()


@pytest.mark.parametrize(
    ("relative_path", "malformed"),
    [
        ("profiles/coder/config.yaml", "[unterminated\n"),
        ("profiles/coder/cron/jobs.json", "{malformed\n"),
    ],
)
def test_prepare_rehearsal_parses_every_input_before_any_write(
    tmp_path, relative_path, malformed
):
    allowed_root, home = _rehearsal_home(tmp_path)
    broken = home / relative_path
    broken.parent.mkdir(parents=True)
    broken.write_text(malformed, encoding="utf-8")
    root_config = (home / "config.yaml").read_bytes()

    with pytest.raises(ValueError, match="unreadable"):
        _prepare_test_home(allowed_root, home)

    assert (home / "config.yaml").read_bytes() == root_config
    assert broken.read_text(encoding="utf-8") == malformed
    assert not (home / "rehearsal.json").exists()


def test_prepare_rehearsal_atomic_failure_leaves_no_marker_or_truncated_file(
    tmp_path, monkeypatch
):
    allowed_root, home = _rehearsal_home(tmp_path)
    profile = home / "profiles" / "coder"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("profile: old\n", encoding="utf-8")
    original_root = (home / "config.yaml").read_bytes()
    original_profile = (profile / "config.yaml").read_bytes()
    real_replace = os.replace
    replace_count = 0

    def fail_second_replace(source, destination):
        nonlocal replace_count
        replace_count += 1
        if replace_count == 2:
            raise OSError("injected atomic replace failure")
        return real_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_second_replace)

    with pytest.raises(OSError, match="injected atomic replace failure"):
        _prepare_test_home(allowed_root, home)

    assert not (home / "rehearsal.json").exists()
    for path, old_bytes in (
        (home / "config.yaml", original_root),
        (profile / "config.yaml", original_profile),
    ):
        content = path.read_bytes()
        assert content
        assert content == old_bytes or isinstance(
            yaml.safe_load(content.decode("utf-8")), dict
        )


@pytest.mark.parametrize("unsafe_kind", ["slack", "provider", "hook"])
def test_copied_home_rejects_reenabled_network_path_even_with_updated_hash(
    tmp_path, unsafe_kind
):
    allowed_root, home = _rehearsal_home(tmp_path)
    _prepare_test_home(allowed_root, home)
    _write_migration_evidence(home)
    config_path = home / "config.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if unsafe_kind == "slack":
        config["platforms"]["slack"]["enabled"] = True
    elif unsafe_kind == "provider":
        config["providers"]["rehearsal-disabled"]["enabled"] = True
    else:
        config["hooks"]["outbound"] = [
            {"url": "https://listener.invalid", "events": ["on_session_end"]}
        ]
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    _rehash_marker_file(home, "config.yaml")

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: unsafe sanitized config: config.yaml"
    ]


def test_copied_home_rejects_profile_secret_even_with_updated_hash(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    profile = home / "profiles" / "coder"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("{}\n", encoding="utf-8")
    _prepare_test_home(allowed_root, home)
    _write_migration_evidence(home)
    profile_env = profile / ".env"
    profile_env.write_text("OPENAI_API_KEY=profile-secret\n", encoding="utf-8")
    _rehash_marker_file(home, "profiles/coder/.env")

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: unsafe environment file: profiles/coder/.env"
    ]


def test_copied_home_rejects_project_env_added_after_preparation(
    tmp_path, monkeypatch
):
    allowed_root, home = _rehearsal_home(tmp_path)
    _prepare_test_home(allowed_root, home)
    _write_migration_evidence(home)
    project_env = tmp_path / "late-project.env"
    project_env.write_text("OPENAI_API_KEY=late-secret\n", encoding="utf-8")
    monkeypatch.setattr(
        acceptance, "_project_env_paths", lambda: (project_env,)
    )

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: project environment fallback is present"
    ]


def test_copied_home_rejects_missing_rehearsal_marker(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    _write_migration_evidence(home)

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: missing rehearsal.json"
    ]


def test_copied_home_rejects_partial_preparation(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    profile = home / "profiles" / "coder"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("{}\n", encoding="utf-8")
    _prepare_test_home(allowed_root, home)
    _write_migration_evidence(home)
    (profile / ".op.env").unlink()

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: sanitized file missing: profiles/coder/.op.env"
    ]


def test_copied_home_rejects_dropped_cap_and_stale_migration_output(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    _prepare_test_home(allowed_root, home)
    (home / "before.json").write_text(
        json.dumps({"schema_version": 23, "delegation": {"max_async_children": 3}})
    )
    (home / "after.json").write_text(
        json.dumps({"schema_version": 33, "delegation": {}})
    )
    (home / "migration.json").write_text(
        json.dumps({"candidate_sha": "b" * 40, "migration_status": "passed"})
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": TEST_CANDIDATE_SHA,
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: destination max_concurrent_children is not 3",
        f"copied-home: migration output candidate_sha {'b' * 40!r} does not match {TEST_CANDIDATE_SHA!r}",
    ]


def test_copied_home_requires_source_cap_evidence(tmp_path):
    allowed_root, home = _rehearsal_home(tmp_path)
    _prepare_test_home(allowed_root, home)
    (home / "before.json").write_text(
        json.dumps({"schema_version": 23, "delegation": {}})
    )
    (home / "after.json").write_text(
        json.dumps({"schema_version": 33, "delegation": {"max_concurrent_children": 3}})
    )
    (home / "migration.json").write_text(
        json.dumps(
            {
                "candidate_sha": TEST_CANDIDATE_SHA,
                "migration_status": "passed",
            }
        )
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": TEST_CANDIDATE_SHA,
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )

    assert validate_copied_home(home, allowed_root=allowed_root).errors == [
        "copied-home: source max_async_children is not 3"
    ]


def test_parse_test_log_cli_normalizes_missing_input(tmp_path, capsys):
    exit_code = acceptance_main(
        [
            "parse-test-log",
            "--log",
            str(tmp_path / "missing.log"),
            "--exit-code",
            str(tmp_path / "missing.exit"),
            "--candidate-sha",
            "candidate",
            "--json",
            str(tmp_path / "out.json"),
        ]
    )

    assert exit_code == 1
    assert capsys.readouterr().out == "parse-test-log: malformed input\n"


def test_direct_script_validates_conforming_markdown_pristine_baseline(tmp_path):
    baseline = tmp_path / "pristine.md"
    baseline.write_text(_markdown_baseline())

    completed = subprocess.run(
        [sys.executable, str(DIRECT_ACCEPTANCE_SCRIPT), "validate-pristine", str(baseline)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_direct_script_rejects_incomplete_markdown_pristine_baseline(tmp_path):
    baseline = tmp_path / "pristine.md"
    baseline.write_text(_markdown_baseline(include_candidate_rule=False))

    completed = subprocess.run(
        [sys.executable, str(DIRECT_ACCEPTANCE_SCRIPT), "validate-pristine", str(baseline)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    assert completed.stdout == "pristine: markdown missing candidate comparison rule\n"
    assert completed.stderr == ""


def test_direct_script_rejects_malformed_markdown_pristine_baseline(tmp_path):
    baseline = tmp_path / "pristine.md"
    baseline.write_text("# Incomplete baseline\n")

    completed = subprocess.run(
        [sys.executable, str(DIRECT_ACCEPTANCE_SCRIPT), "validate-pristine", str(baseline)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    assert completed.stdout == "pristine: markdown missing exact-tag SHA\n"
    assert completed.stderr == ""


def test_direct_script_accepts_wrapped_candidate_comparison_rule(tmp_path):
    baseline = tmp_path / "pristine.md"
    baseline.write_text(_markdown_baseline(wrap_candidate_rule=True))

    completed = subprocess.run(
        [sys.executable, str(DIRECT_ACCEPTANCE_SCRIPT), "validate-pristine", str(baseline)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""

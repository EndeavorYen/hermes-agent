import json
import subprocess
import sys
from pathlib import Path

import yaml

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
    home = tmp_path / "isolated-home"

    result = prepare_rehearsal(home, 9432)

    assert result == {
        "api_port": 9432,
        "home": str(home),
        "isolated_home": True,
    }
    assert validate_copied_home(home).errors == [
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
    assert validate_copied_home(home).errors == ["copied-home: missing source_config"]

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
        json.dumps({"candidate_sha": "candidate", "migration_status": "passed"})
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": "candidate",
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )
    assert validate_copied_home(home).errors == []


def test_prepare_rehearsal_disables_copied_network_and_provider_paths(tmp_path):
    home = tmp_path / "isolated-home"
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
        "platforms": {
            "slack": {"enabled": True},
            "api_server": {"enabled": True, "host": "0.0.0.0", "port": 9999},
        },
        "gateway": {
            "multiplex_profiles": True,
            "platforms": {"telegram": {"enabled": True}},
            "webhook": {"enabled": True},
        },
        "slack": {"enabled": True},
        "hooks": {
            "outbound": [
                {"url": "https://listener.invalid/events", "events": ["on_session_end"]}
            ]
        },
        "image_gen": {"provider": "xai", "model": "image-model"},
        "video_gen": {"provider": "xai", "model": "video-model"},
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

    prepare_rehearsal(home, 19091)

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
    assert prepared["model"]["provider"] == "rehearsal-disabled"
    assert prepared["fallback_model"]["provider"] == "rehearsal-disabled"
    assert prepared["image_gen"]["provider"] == "rehearsal-disabled"
    assert prepared["video_gen"]["provider"] == "rehearsal-disabled"
    assert all(not block["enabled"] for block in prepared["providers"].values())
    assert prepared["providers"]["rehearsal-disabled"]["enabled"] is False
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
    jobs = json.loads((cron_dir / "jobs.json").read_text(encoding="utf-8"))["jobs"]
    assert jobs == [{"id": "copied-job", "enabled": False, "state": "paused"}]


def test_copied_home_rejects_dropped_cap_and_stale_migration_output(tmp_path):
    home = tmp_path / "copied-home"
    home.mkdir()
    (home / "before.json").write_text(
        json.dumps({"schema_version": 23, "delegation": {"max_async_children": 3}})
    )
    (home / "after.json").write_text(
        json.dumps({"schema_version": 33, "delegation": {}})
    )
    (home / "migration.json").write_text(
        json.dumps({"candidate_sha": "older", "migration_status": "passed"})
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": "candidate",
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )

    assert validate_copied_home(home).errors == [
        "copied-home: destination max_concurrent_children is not 3",
        "copied-home: migration output candidate_sha 'older' does not match 'candidate'",
    ]


def test_copied_home_requires_source_cap_evidence(tmp_path):
    home = tmp_path / "copied-home"
    home.mkdir()
    (home / "before.json").write_text(
        json.dumps({"schema_version": 23, "delegation": {}})
    )
    (home / "after.json").write_text(
        json.dumps({"schema_version": 33, "delegation": {"max_concurrent_children": 3}})
    )
    (home / "migration.json").write_text(
        json.dumps({"candidate_sha": "candidate", "migration_status": "passed"})
    )
    (home / "copied-home.json").write_text(
        json.dumps(
            {
                "candidate_sha": "candidate",
                "source_config": "before.json",
                "destination_config": "after.json",
                "migration_output": "migration.json",
            }
        )
    )

    assert validate_copied_home(home).errors == [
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

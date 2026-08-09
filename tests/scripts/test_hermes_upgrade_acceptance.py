import json

from scripts.hermes_upgrade_acceptance import (
    compare_baseline,
    parse_test_log,
    prepare_rehearsal,
    validate_copied_home,
    validate_pristine,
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
    assert validate_copied_home(home).errors == []

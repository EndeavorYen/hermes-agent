# Hermes v0.20.0 Complete Local Upgrade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Promote a clean upstream Hermes Agent v0.20.0 candidate through `upgrade/v2026.8.3 -> local/main -> runtime/current` while preserving every currently used local workflow and proving that no v0.20.0 capability was shadowed or lost.

**Architecture:** Start the upgrade branch at the exact peeled upstream tag `3c27eb6234bf91b8ceee9e9071591b31e9b148cb`, never by merging or rebasing the existing local branch. Inventory local behavior and live callers into a machine-validated manifest, then migrate contracts in four independently reviewable waves: governance/configuration, agent lifecycle, gateway/delivery, and external visual/control engines. Compare the final candidate with a pristine macOS baseline, rehearse against copied state and alternate ports, then promote one reviewed SHA through the protected integration and runtime pointers.

**Tech Stack:** Python 3.11-3.13, `uv`, pytest 9, `scripts/run_tests.sh`, Ruff, `ty`, Git worktrees, launchd, SQLite copied-state rehearsal, Hermes plugin SDK, Slack Bolt/SDK, local provider profiles.

## Global Constraints

- Release tag: `v2026.8.3`; release commit: `3c27eb6234bf91b8ceee9e9071591b31e9b148cb`.
- Accepted and live starting SHA: `6d7ede761`; re-read both role refs before execution and stop if either moved without a new approved baseline.
- Promotion is one way: `upstream tag -> upgrade/v2026.8.3 -> fork-local PR/CI -> local/main -> runtime/current`.
- Never develop on or open a PR from `main`, `local/main`, or `runtime/current`.
- The upgrade worktree owns a worktree-local `.venv`; do not reuse or mutate the shared/live venv.
- Every current local behavior receives exactly one of: `discard`, `upstream-equivalent`, `port-as-config/plugin/skill`, `port-core-required`, or `upstream-pr-candidate`.
- `upstream-equivalent` requires code, documentation, tests, and runtime-wiring evidence plus caller migration.
- Every `port-core-required` row requires a current live caller, a failing pristine-v0.20 contract test, an upstream-equivalent search result, and an exit condition.
- No upstream issue or pull request is authorized. Upgrade and topic branches push to `origin` only.
- Private prompts, credentials, copied databases, generated media, provider responses, Slack payloads, cache contents, platform metadata, and runtime ledgers stay outside Git.
- TDD applies to every behavior change: failing focused contract, minimal implementation, focused pass, relevant wave suite.
- A pristine v0.20.0 macOS failure is an exception only when reproduced before local ports and unchanged in the candidate.
- Artifact-quality claims require image/audio/video observations; a successful provider response or metadata record alone is insufficient.
- A provider or feature without credentials, hardware, or endpoints must fail as `setup_required` with named prerequisites, never as an aesthetic failure or generic timeout.
- Current free disk space is not assumed. Require at least 15 GiB available before creating the full worktree and 10 GiB before full-suite/rehearsal gates.

---

## File and Artifact Map

The following files are the durable control surface for the upgrade. Runtime evidence files under `~/.hermes/upgrade-evidence/v2026.8.3/` are intentionally untracked.

| File | Responsibility |
| --- | --- |
| `docs/hermes-v0.20-local-port-manifest.md` | One row per current local behavior: caller, classification, retained path, tests, runtime proof, privacy disposition, and exit condition. |
| `docs/hermes-v0.20-conflict-ledger.md` | One row per overlapping live-contract path and its upstream-base/port/remove decision. |
| `docs/hermes-v0.20-pristine-baseline.md` | Exact pristine tag, environment, commands, pass/fail counts, and reproducible macOS exceptions. |
| `docs/hermes-v0.20-requirement-test-matrix.md` | Requirement-to-focused-suite/rehearsal/live-smoke mapping and current status. |
| `docs/hermes-v0.20-cutover-runbook.md` | Freeze, backup, drain, promotion, launchd restart, SHA/readback, live smoke, and forward-rollback procedure. |
| `scripts/hermes_upgrade_inventory.py` | Generates deterministic local/upstream path inventory and validates manifest coverage. |
| `tests/scripts/test_hermes_upgrade_inventory.py` | Locks manifest vocabulary, coverage, privacy, and deterministic inventory behavior. |
| `scripts/hermes_upgrade_acceptance.py` | Validates the requirement matrix, copied-state/rehearsal evidence schema, SHA equality, and allowed baseline exceptions. |
| `tests/scripts/test_hermes_upgrade_acceptance.py` | Locks fail-closed acceptance behavior without touching live state. |
| `tests/upgrade/test_local_contract_catalog.py` | Ensures each current local workflow has a manifest row and an existing focused test target. |
| `tests/upgrade/test_v020_capability_surface.py` | Proves v0.20.0 feature registrations remain reachable after local ports. |
| `.gitignore` | Excludes only upgrade rehearsal/evidence outputs if an existing general rule does not already cover them. |

Existing production roots are ported in place, not duplicated under an upgrade namespace:

- Agent lifecycle: `agent/codex_runtime.py`, `agent/codex_responses_adapter.py`, `agent/transports/codex*.py`, `agent/memory_manager.py`, `agent/memory_provider.py`, `agent/turn_control.py`, `agent/turn_finalizer.py`, `agent/turn_retry_state.py`.
- Gateway and delivery: `gateway/readiness.py`, `gateway/drain_control.py`, `gateway/delivery.py`, `gateway/delivery_ledger.py`, `gateway/session_state.py`, `gateway/run.py`, `cron/`, `plugins/platforms/slack/`.
- Provider/config/plugin surfaces: `hermes_cli/config.py`, `hermes_cli/config_migrations.py`, `hermes_cli/plugins.py`, `hermes_cli/service_manager.py`, `providers/`, `plugins/image_gen/`, `plugins/video_gen/`, `skills/`.
- External engines: `agent/visual/`, `agent/turn_control.py`, `tools/visual_agent_tool.py`, `tools/visual_package_tool.py`, `tools/image_generation_tool.py`, `tools/video_generation_tool.py`, `plugins/story_video/`, `plugins/toonflow_control/`, `scripts/visual_scheduled_self_validation.py`, `scripts/smoke_toonflow_control.py`.

---

### Task 1: Freeze the accepted baseline and clear preflight blockers

**Files:**
- Create locally, never commit: `~/.hermes/upgrade-evidence/v2026.8.3/preflight/`
- Reference: `docs/hermes-branch-governance.md`
- Reference: `docs/hermes-release-upgrade-guideline.md`
- Modify only if the service definition is genuinely stale: the exact launchd plist resolved by `hermes gateway status`

**Interfaces:**
- Consumes: current protected refs, live editable-install path, launchd service definition, provider/plugin/cron inventory.
- Produces: `preflight.json`, `gateway-status.before.txt`, `pip-show.before.txt`, `worktrees.before.txt`, checksummed local config/state backups, and a clean baseline decision.

- [ ] **Step 1: Re-read governance and resolve role SHAs without mutation**

```bash
cd /Users/simon/.hermes/hermes-agent
sed -n '1,260p' /Users/simon/.hermes/docs/hermes-branch-governance.md
sed -n '1,220p' /Users/simon/.hermes/docs/hermes-release-upgrade-guideline.md
git fetch --prune --tags upstream
git fetch --prune --tags origin
git rev-parse local/main origin/local/main runtime/current origin/runtime/current 'v2026.8.3^{}'
git status --short --branch
git worktree list --porcelain
```

Expected: all four accepted/live refs initially resolve to `6d7ede761`; the peeled tag resolves to `3c27eb6234bf91b8ceee9e9071591b31e9b148cb`; `local/main` and the runtime worktree are clean. Stop and write a new baseline note if any protected ref moved.

- [ ] **Step 2: Require safe storage headroom**

```bash
available_kib=$(df -Pk /Users/simon/.hermes | awk 'NR==2 {print $4}')
test "$available_kib" -ge 15728640
```

Expected: exit 0 with at least 15 GiB available. Do not delete existing worktrees or user data to manufacture space.

- [ ] **Step 3: Capture runtime truth and caller inventory locally**

```bash
evidence="$HOME/.hermes/upgrade-evidence/v2026.8.3/preflight"
mkdir -p "$evidence"
git worktree list --porcelain > "$evidence/worktrees.before.txt"
hermes_bin=$(command -v hermes)
runtime_python=$(sed -n '1s/^#!//p' "$hermes_bin")
"$runtime_python" -m pip show hermes-agent > "$evidence/pip-show.before.txt"
hermes gateway status > "$evidence/gateway-status.before.txt" 2>&1
hermes cron list --all > "$evidence/cron.before.txt"
hermes plugins list --json > "$evidence/plugins.before.json"
```

Expected: files contain no command errors. Keep these outside Git because they can reveal local paths, jobs, providers, and plugin state.

- [ ] **Step 4: Resolve the stale launchd definition at the current accepted SHA**

Run the read-only status/doctor path first, then use Hermes' service manager to reinstall only the resolved gateway service:

```bash
hermes gateway status
hermes doctor
hermes gateway stop
hermes gateway install --force --start-now
hermes gateway status
```

Expected: launchd supervision is healthy, the stale-definition warning is absent, and the interpreter from the `hermes` entry-point shebang still reports an editable project at the `runtime/current` worktree on `6d7ede761`. If the warning persists, stop; do not waive it inside the upgrade branch.

- [ ] **Step 5: Back up private state/config without staging it**

```bash
evidence="$HOME/.hermes/upgrade-evidence/v2026.8.3/preflight"
hermes backup --quick --label pre-v2026.8.3 \
  --output "$evidence/hermes-pre-upgrade-backup.zip"
shasum -a 256 "$evidence/hermes-pre-upgrade-backup.zip" \
  > "$evidence/hermes-pre-upgrade-backup.sha256"
git status --short
```

Expected: backup and checksum exist only under the local evidence directory; the repository remains clean.

---

### Task 2: Create the exact-tag upgrade lab and pristine environment

**Files:**
- Create worktree: `/Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3`
- Create local environment: `/Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3/.venv/`
- Do not modify source in this task.

**Interfaces:**
- Consumes: exact release commit and green Task 1 preflight.
- Produces: branch `upgrade/v2026.8.3`, isolated worktree, frozen dev environment, and branch/base proof.

- [ ] **Step 1: Prove the branch name and absence of competing upgrade labs**

```bash
cd /Users/simon/.hermes/hermes-agent
python3 scripts/hermes_branch_governance.py validate-branch upgrade/v2026.8.3
git branch --list 'upgrade/v*'
git worktree list --porcelain
test -z "$(git branch --list upgrade/v2026.8.3)"
```

Expected: governance accepts the name and no existing `upgrade/v2026.8.3` branch/worktree exists. If another active upgrade branch exists, identify its owner and retire it only through governance; do not delete it automatically.

- [ ] **Step 2: Create the worktree directly from the peeled tag**

```bash
git worktree add \
  /Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3 \
  -b upgrade/v2026.8.3 \
  3c27eb6234bf91b8ceee9e9071591b31e9b148cb
git -C /Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3 merge-base --is-ancestor \
  3c27eb6234bf91b8ceee9e9071591b31e9b148cb HEAD
git -C /Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3 rev-list --count \
  3c27eb6234bf91b8ceee9e9071591b31e9b148cb..HEAD
```

Expected: ancestor check passes and the commit count is `0`.

- [ ] **Step 3: Install the frozen v0.20.0 development environment**

```bash
cd /Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3
unset VIRTUAL_ENV UV_PROJECT_ENVIRONMENT PYTHONPATH
uv sync --extra dev --extra all --frozen
.venv/bin/python --version
uv pip show --python .venv/bin/python hermes-agent
```

Expected: Python is `>=3.11,<3.14`, the editable project location is the upgrade worktree, and no shared/runtime venv path appears.

- [ ] **Step 4: Commit no-op proof is unnecessary**

```bash
git status --short --branch
```

Expected: clean `upgrade/v2026.8.3`; do not create an empty commit.

---

### Task 3: Add machine-validated inventory and acceptance controls

**Files:**
- Create: `scripts/hermes_upgrade_inventory.py`
- Create: `scripts/hermes_upgrade_acceptance.py`
- Create: `tests/scripts/test_hermes_upgrade_inventory.py`
- Create: `tests/scripts/test_hermes_upgrade_acceptance.py`
- Create: `tests/upgrade/test_local_contract_catalog.py`
- Create: `tests/upgrade/test_v020_capability_surface.py`
- Modify if needed: `.gitignore`

**Interfaces:**
- Consumes: `--local-ref local/main`, `--upstream-ref v2026.8.3`, manifest Markdown tables, requirement-matrix Markdown tables, and JSON rehearsal evidence.
- Produces: `InventoryRow(path, side, status, overlap)`, `ManifestRow(contract_id, classification, callers, retained_paths, tests, runtime_evidence, privacy, exit_condition)`, and a non-zero CLI exit for incomplete or unsafe evidence.

- [ ] **Step 1: Write failing tests for the inventory vocabulary and coverage**

```python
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


def test_port_core_required_needs_live_caller_test_and_exit_condition(tmp_path):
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
```

- [ ] **Step 2: Run the tests and confirm the missing-module failure**

```bash
scripts/run_tests.sh tests/scripts/test_hermes_upgrade_inventory.py tests/scripts/test_hermes_upgrade_acceptance.py -q
```

Expected: FAIL because `scripts.hermes_upgrade_inventory` and `scripts.hermes_upgrade_acceptance` do not exist.

- [ ] **Step 3: Implement the deterministic inventory and validators**

```python
CLASSIFICATIONS = {
    "discard",
    "upstream-equivalent",
    "port-as-config/plugin/skill",
    "port-core-required",
    "upstream-pr-candidate",
}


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


def validate_row(row: ManifestRow) -> ValidationResult:
    errors: list[str] = []
    if row.classification not in CLASSIFICATIONS:
        errors.append(f"{row.contract_id}: unsupported classification {row.classification!r}")
    if row.classification == "port-core-required" and not all(
        [row.callers, row.tests, row.runtime_evidence, row.exit_condition]
    ):
        errors.append(
            f"{row.contract_id}: port-core-required requires callers, tests, runtime_evidence, and exit_condition"
        )
    return ValidationResult(errors=errors)
```

`hermes_upgrade_inventory.py inventory` must use `git diff --name-status <merge-base>..<ref>` for local and upstream sides, sort by path, and emit JSON without timestamps so the same refs produce byte-identical output. `validate-manifest` must reject duplicate IDs, missing columns, nonexistent retained/test paths, private path patterns (`state.db`, `.env`, `cache`, `ledger`, media extensions), empty caller migrations for `upstream-equivalent`, and missing exit conditions for core ports.

`hermes_upgrade_acceptance.py` subcommands and their inputs are fixed as follows:

```text
validate-matrix PATH
parse-test-log --log PATH --exit-code PATH --candidate-sha SHA --json PATH
list-failures PATH
validate-pristine PATH
compare-baseline --pristine PATH --candidate PATH --candidate-sha SHA
prepare-rehearsal --home PATH --api-port INTEGER
validate-copied-home PATH
validate-rehearsal PATH
validate-role-shas --repo PATH --accepted-sha SHA
validate-runbook PATH
```

Each subcommand returns exit `0` only when all required fields and referenced
evidence exist; all parse, freshness, SHA, or requirement errors return exit
`1` with one normalized error per line.

It must fail closed when evidence is absent, malformed, older than the candidate SHA, or contains a failure not present in the pristine baseline.

- [ ] **Step 4: Add capability-surface and catalog tests**

```python
@pytest.mark.parametrize(
    ("contract_id", "test_path"),
    [
        ("codex-session-continuity", "tests/agent/transports/test_codex_app_server_session.py"),
        ("memory-boundary", "tests/agent/test_memory_boundary_commit.py"),
        ("cron-heartbeat", "tests/cron/test_script_claim_heartbeat.py"),
        ("slack-current-media", "tests/tools/test_slack_send_message_media.py"),
        ("external-turn-control", "tests/agent/test_turn_control_contract.py"),
        ("visual-agent-mode", "tests/visual/test_agent_mode_handoff.py"),
        ("story-video", "tests/plugins/story_video/test_production_runner.py"),
        ("toonflow-control", "tests/plugins/toonflow_control/test_tools.py"),
    ],
)
def test_current_contract_has_existing_test(contract_id, test_path, manifest):
    assert contract_id in manifest
    assert Path(test_path).is_file()
```

`test_v020_capability_surface.py` must assert import/registration reachability for `agent.outbound_webhooks`, A2A plugin discovery, voice/wake commands, grounded-citations skill, redirect steering, compression/tool recovery, CLI power commands, and desktop/plugin SDK descriptors. Do not call external services in this test.

- [ ] **Step 5: Run focused tests, hygiene, and commit**

```bash
scripts/run_tests.sh \
  tests/scripts/test_hermes_upgrade_inventory.py \
  tests/scripts/test_hermes_upgrade_acceptance.py \
  tests/upgrade/test_local_contract_catalog.py \
  tests/upgrade/test_v020_capability_surface.py -q
.venv/bin/ruff check scripts/hermes_upgrade_inventory.py scripts/hermes_upgrade_acceptance.py tests/scripts tests/upgrade
git diff --check
git add scripts/hermes_upgrade_inventory.py scripts/hermes_upgrade_acceptance.py \
  tests/scripts/test_hermes_upgrade_inventory.py tests/scripts/test_hermes_upgrade_acceptance.py \
  tests/upgrade/test_local_contract_catalog.py tests/upgrade/test_v020_capability_surface.py .gitignore
git commit -m "test: add v0.20 upgrade acceptance controls"
```

Expected: focused tests and Ruff pass; commit contains no runtime evidence.

---

### Task 4: Establish and record the pristine v0.20.0 macOS baseline

**Files:**
- Create: `docs/hermes-v0.20-pristine-baseline.md`
- Create locally: `~/.hermes/upgrade-evidence/v2026.8.3/pristine/results.json`
- Do not modify production code.

**Interfaces:**
- Consumes: exact-tag environment before any local production ports.
- Produces: per-test-file pass/fail counts, failure fingerprints, platform classification, and the only allowed candidate comparison baseline.

- [ ] **Step 1: Check out the pristine release commit in a detached auxiliary worktree**

```bash
cd /Users/simon/.hermes/hermes-agent
upgrade=/Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3
pristine=/Users/simon/.hermes/hermes-agent/.worktrees/pristine-v2026-8-3
git worktree add --detach "$pristine" 3c27eb6234bf91b8ceee9e9071591b31e9b148cb
cd "$pristine"
uv sync --extra dev --extra all --frozen
```

- [ ] **Step 2: Run the canonical full suite once and preserve the raw machine result locally**

```bash
evidence="$HOME/.hermes/upgrade-evidence/v2026.8.3/pristine"
upgrade=/Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3
pristine=/Users/simon/.hermes/hermes-agent/.worktrees/pristine-v2026-8-3
mkdir -p "$evidence"
set +e
"$pristine/scripts/run_tests.sh" -j 8 > "$evidence/full-suite.log" 2>&1
printf '%s\n' "$?" > "$evidence/exit-code.txt"
set -e
"$upgrade/.venv/bin/python" "$upgrade/scripts/hermes_upgrade_acceptance.py" parse-test-log \
  --log "$evidence/full-suite.log" \
  --exit-code "$evidence/exit-code.txt" \
  --candidate-sha 3c27eb6234bf91b8ceee9e9071591b31e9b148cb \
  --json "$evidence/results.json"
```

Expected: the full-suite command may be non-zero. The parser produces a complete per-file result set from the canonical runner log; a parse failure blocks the baseline.

- [ ] **Step 3: Re-run every failing file independently**

```bash
upgrade=/Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3
pristine=/Users/simon/.hermes/hermes-agent/.worktrees/pristine-v2026-8-3
"$upgrade/.venv/bin/python" "$upgrade/scripts/hermes_upgrade_acceptance.py" list-failures \
  "$HOME/.hermes/upgrade-evidence/v2026.8.3/pristine/results.json" \
  > "$HOME/.hermes/upgrade-evidence/v2026.8.3/pristine/failing-files.txt"
cd "$pristine"
while IFS= read -r test_file; do
  "$pristine/scripts/run_tests.sh" "$test_file" -x -vv
done < "$HOME/.hermes/upgrade-evidence/v2026.8.3/pristine/failing-files.txt"
```

Expected: each documented exception reproduces. A flaky/non-reproducible failure is investigated and rerun; it is not silently admitted to the baseline.

- [ ] **Step 4: Write the versionable baseline without private output**

The Markdown document must contain: release SHA, macOS/Python/uv versions, install command, full-suite command, totals, one row per reproducible failing test with normalized assertion fingerprint, classification, and candidate comparison rule. Do not paste environment variables, home paths beyond the repo, prompts, credentials, or provider payloads.

Return to the upgrade worktree before creating the document:

```bash
cd /Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3
```

- [ ] **Step 5: Validate, remove the auxiliary worktree, and commit**

```bash
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-pristine \
  docs/hermes-v0.20-pristine-baseline.md
git diff --check
git add docs/hermes-v0.20-pristine-baseline.md
git commit -m "docs: record pristine v0.20 macOS baseline"
git -C /Users/simon/.hermes/hermes-agent worktree remove \
  /Users/simon/.hermes/hermes-agent/.worktrees/pristine-v2026-8-3
```

Expected: only the sanitized baseline document is committed.

---

### Task 5: Build the complete local port manifest, conflict ledger, and test matrix

**Files:**
- Create: `docs/hermes-v0.20-local-port-manifest.md`
- Create: `docs/hermes-v0.20-conflict-ledger.md`
- Create: `docs/hermes-v0.20-requirement-test-matrix.md`
- Reference: `docs/hermes-v0.19-local-port-manifest.md`
- Test: `tests/upgrade/test_local_contract_catalog.py`

**Interfaces:**
- Consumes: deterministic inventory, current live caller evidence, v0.19 manifest as non-authoritative history, exact v0.20 source/tests/docs/runtime wiring.
- Produces: complete classification and executable verification map for Tasks 6-10.

- [ ] **Step 1: Generate the deterministic local/upstream inventory**

```bash
mkdir -p "$HOME/.hermes/upgrade-evidence/v2026.8.3/inventory"
.venv/bin/python scripts/hermes_upgrade_inventory.py inventory \
  --repo /Users/simon/.hermes/hermes-agent \
  --merge-base 9de9c25f620ff7f1ce0fd5457d596052d5159596 \
  --local-ref local/main \
  --upstream-ref v2026.8.3 \
  --json "$HOME/.hermes/upgrade-evidence/v2026.8.3/inventory/paths.json"
```

- [ ] **Step 2: Populate contract rows, not commit rows**

Create explicit rows for at least these contract IDs and their named callers/tests:

```text
branch-governance, privacy-gates, provider-profiles, codex-session-continuity,
memory-boundary, goal-continuation, turn-finalization, approval-and-redirect,
gateway-readiness-and-drain, cron-heartbeat, slack-current-media,
slack-visual-reference-intake, restart-redelivery-dedupe,
external-turn-control, raphael-control, visual-agent-mode, image-first-video,
visual-learning-audit, story-video, toonflow-control
```

Every row must name actual config/jobs/scripts/tool names/runtime docs that call the behavior. A `discard` row must show the caller search command and zero current callers. An `upstream-equivalent` row must name v0.20 code, docs, test, and a runtime-wiring probe.

- [ ] **Step 3: Populate the overlap ledger with exact path decisions**

The first required ledger rows are:

```text
.github/workflows/ci.yml
agent/codex_runtime.py
agent/codex_responses_adapter.py
agent/memory_manager.py
agent/memory_provider.py
agent/turn_finalizer.py
agent/transports/codex_app_server.py
agent/transports/codex_app_server_session.py
cron/scheduler.py
gateway/delivery.py
gateway/delivery_ledger.py
gateway/readiness.py
gateway/run.py
hermes_cli/config.py
hermes_cli/config_migrations.py
hermes_cli/service_manager.py
plugins/platforms/slack/adapter.py
scripts/run_tests.sh
tools/image_generation_tool.py
tools/send_message_tool.py
tools/video_generation_tool.py
```

For each path record `upstream_base`, `local_contract`, `decision`, `target_path`, `focused_tests`, and `exit_condition`. Add every other overlapping path referenced by a manifest row.

- [ ] **Step 4: Map every acceptance requirement to four proof levels**

Each matrix row has columns `requirement`, `focused`, `wave_suite`, `rehearsal`, `live`, `status`. Use `not_applicable` only with a reason; blank cells fail validation. Live-only rows include launchd PID/command, provider, Slack, cron, and artifact delivery. Repository-only rows include static capability registration and privacy scans.

- [ ] **Step 5: Validate and commit the classification artifacts**

```bash
.venv/bin/python scripts/hermes_upgrade_inventory.py validate-manifest \
  docs/hermes-v0.20-local-port-manifest.md
.venv/bin/python scripts/hermes_upgrade_inventory.py validate-conflicts \
  --inventory "$HOME/.hermes/upgrade-evidence/v2026.8.3/inventory/paths.json" \
  --manifest docs/hermes-v0.20-local-port-manifest.md \
  --ledger docs/hermes-v0.20-conflict-ledger.md
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-matrix \
  docs/hermes-v0.20-requirement-test-matrix.md
scripts/run_tests.sh tests/upgrade/test_local_contract_catalog.py -q
git diff --check
git add docs/hermes-v0.20-local-port-manifest.md \
  docs/hermes-v0.20-conflict-ledger.md \
  docs/hermes-v0.20-requirement-test-matrix.md
git commit -m "docs: classify v0.20 local contracts"
```

Expected: all current workflows have exactly one row; no core port lacks its exit condition.

---

### Task 6: Port governance, configuration, providers, plugins, and skills

**Files:**
- Modify: `.githooks/pre-push`
- Modify: `.github/workflows/ci.yml`
- Modify: `scripts/hermes_branch_governance.py`
- Modify: `hermes_cli/config.py`
- Modify: `hermes_cli/config_migrations.py`
- Modify: `hermes_cli/plugins.py`
- Modify: `providers/`
- Modify: `plugins/image_gen/openai-codex/`
- Modify: `plugins/image_gen/xai/`
- Modify: `plugins/video_gen/xai/`
- Modify: `skills/`
- Tests: `tests/scripts/test_hermes_branch_governance.py`, `tests/hermes_cli/test_config.py`, `tests/hermes_cli/test_config_validation.py`, `tests/hermes_cli/test_plugins.py`, `tests/providers/test_provider_profiles.py`, `tests/plugins/image_gen/test_openai_codex_provider.py`, `tests/plugins/image_gen/test_xai_provider.py`, `tests/plugins/video_gen/test_xai_plugin.py`, `tests/skills/`

**Interfaces:**
- Consumes: manifest rows `branch-governance`, `privacy-gates`, `provider-profiles` and durable-skill rows.
- Produces: local policy expressed through v0.20 config/plugin/skill extension points; unselected providers never block readiness.

- [ ] **Step 1: Write or copy only the missing v0.20 contract assertions**

At minimum assert:

```python
def test_unselected_fallback_provider_is_not_setup_blocker(config):
    config["image_gen"] = {"provider": "openai-codex"}
    config["video_gen"] = {"provider": "xai"}
    report = build_readiness_report(config)
    assert "FAL_KEY" not in report.missing_prerequisites


def test_local_pr_base_is_local_main():
    assert required_pr_base("upgrade/v2026.8.3") == "local/main"
```

- [ ] **Step 2: Run the focused tests on pristine v0.20 and confirm only missing local contracts fail**

```bash
scripts/run_tests.sh \
  tests/scripts/test_hermes_branch_governance.py \
  tests/hermes_cli/test_config.py \
  tests/hermes_cli/test_config_validation.py \
  tests/hermes_cli/test_plugins.py \
  tests/providers/test_provider_profiles.py \
  tests/plugins/image_gen/test_openai_codex_provider.py \
  tests/plugins/image_gen/test_xai_provider.py \
  tests/plugins/video_gen/test_xai_plugin.py \
  tests/skills/ -x -q
```

Expected: new local assertions fail for missing behavior, while existing upstream tests remain green/baseline-classified.

- [ ] **Step 3: Port the smallest extension-level implementation**

Use v0.20 schemas and plugin registrations as the base. Port local governance as local policy, preserve configured `openai-codex`/`xai` routes, migrate callers before removing compatibility keys, and keep provider health separate from aesthetic preference. Do not copy v0.19 core config files wholesale.

- [ ] **Step 4: Run the wave suite and static gates**

```bash
scripts/run_tests.sh \
  tests/scripts/test_hermes_branch_governance.py \
  tests/hermes_cli/test_config.py \
  tests/hermes_cli/test_config_validation.py \
  tests/hermes_cli/test_plugins.py \
  tests/providers/ tests/plugins/image_gen/ tests/plugins/video_gen/ tests/skills/ -q
.venv/bin/ruff check scripts/hermes_branch_governance.py hermes_cli providers plugins skills tests
.venv/bin/ty check agent hermes_cli gateway cron tools
git diff --check
```

- [ ] **Step 5: Update the manifest/ledger and commit**

Set only proven Task 6 rows to `implemented`; record exact test commands and upstream-equivalent wiring evidence.

```bash
git add .githooks .github/workflows/ci.yml scripts/hermes_branch_governance.py \
  hermes_cli providers plugins/image_gen plugins/video_gen skills tests \
  docs/hermes-v0.20-local-port-manifest.md docs/hermes-v0.20-conflict-ledger.md \
  docs/hermes-v0.20-requirement-test-matrix.md
git commit -m "feat: port v0.20 config and plugin contracts"
```

---

### Task 7: Port Codex, memory, context, goals, and turn lifecycle

**Files:**
- Modify only when a focused contract proves the need: `agent/codex_runtime.py`, `agent/codex_responses_adapter.py`, `agent/transports/codex.py`, `agent/transports/codex_app_server.py`, `agent/transports/codex_app_server_session.py`, `agent/transports/codex_event_projector.py`, `agent/memory_manager.py`, `agent/memory_provider.py`, `agent/turn_control.py`, `agent/turn_finalizer.py`, `agent/turn_retry_state.py`
- Prefer upstream unchanged: `agent/context_compressor.py`, `agent/conversation_compression.py`
- Tests: `tests/agent/test_codex_*`, `tests/agent/transports/test_codex_*`, `tests/agent/test_memory_*`, `tests/agent/test_turn_control_contract.py`, `tests/agent/test_turn_finalizer_*`, `tests/run_agent/test_*compression*`, `tests/run_agent/test_*recovery*`

**Interfaces:**
- Consumes: v0.20 redirect, approval, compression, retry/recovery and tool lifecycle as the base.
- Produces: persistent Codex session identity/events, memory boundary commits, goal continuation, external turn-control hook, and exactly-once finalization without weakening upstream recovery.

- [ ] **Step 1: Add missing contract tests one subsystem at a time**

The required assertions are:

```text
Codex: resume preserves session ID; event projection normalizes tool/call IDs;
       final response persists exactly once after stream completion.
Memory: a turn boundary flushes durable writes; session switch cannot leak user/session scope.
Goals: incomplete durable goal remains continuable; terminal verdict is emitted once.
Turn control: an external controller may approve/redirect/stop within its budget;
              unavailable controller fails open only where the existing contract says optional.
Finalization: interrupt/iteration-limit/error paths preserve valid message alternation and cleanup.
```

Do not add an assertion already covered by a passing v0.20 test; instead cite that test as upstream-equivalent and add only the caller-wiring probe.

- [ ] **Step 2: Confirm each new contract fails for the expected missing local seam**

```bash
scripts/run_tests.sh \
  tests/agent/test_turn_control_contract.py \
  tests/agent/test_memory_boundary_commit.py \
  tests/agent/test_turn_finalizer_final_response_persistence.py \
  tests/agent/transports/test_codex_app_server_session.py \
  tests/agent/transports/test_codex_event_projector.py -x -vv
```

- [ ] **Step 3: Port minimal seams onto v0.20 lifecycle hooks**

Retain `agent/turn_control.py` only if v0.20 has no equivalent hook satisfying the test. Adapt to v0.20 message, retry, redirect, and finalizer types; never restore an old whole-file implementation. For an upstream-equivalent row, migrate all local callers/config/docs, remove the compatibility path, and rerun the same contract.

- [ ] **Step 4: Run the focused and wave suites**

```bash
scripts/run_tests.sh \
  tests/agent/test_codex_* \
  tests/agent/transports/test_codex_* \
  tests/agent/test_memory_* \
  tests/agent/test_turn_control_contract.py \
  tests/agent/test_turn_finalizer_* \
  tests/agent/test_turn_retry_state.py \
  tests/run_agent/test_*compression* \
  tests/run_agent/test_*recovery* -q
```

Expected: no failure beyond the recorded pristine baseline; v0.20 compression/tool recovery tests remain green.

- [ ] **Step 5: Update evidence artifacts and commit**

```bash
git diff --check
git add agent tests/agent tests/run_agent \
  docs/hermes-v0.20-local-port-manifest.md docs/hermes-v0.20-conflict-ledger.md \
  docs/hermes-v0.20-requirement-test-matrix.md
git commit -m "feat: port v0.20 agent lifecycle contracts"
```

---

### Task 8: Port gateway, cron, Slack, restart, and current-only delivery

**Files:**
- Modify only as tests demand: `gateway/readiness.py`, `gateway/drain_control.py`, `gateway/delivery.py`, `gateway/delivery_ledger.py`, `gateway/session_state.py`, `gateway/run.py`, `cron/scheduler.py`, `cron/jobs.py`, `plugins/platforms/slack/adapter.py`, `plugins/platforms/slack/block_kit.py`, `tools/send_message_tool.py`
- Tests: `tests/gateway/test_readiness.py`, `tests/gateway/test_external_drain_control.py`, `tests/gateway/test_delivery*.py`, `tests/gateway/test_restart_*`, `tests/gateway/test_session_state_cleanup.py`, `tests/gateway/test_slack*.py`, `tests/gateway/test_visual_reference_context.py`, `tests/cron/`, `tests/tools/test_slack_send_message_media.py`

**Interfaces:**
- Consumes: v0.20 readiness/drain, delivery ledger, session-state and platform-plugin contracts.
- Produces: cron heartbeat/ledger continuity, restart/resume, Slack mentions/replies, native selected-media upload, visual-reference intake, and duplicate/stale delivery suppression.

- [ ] **Step 1: Add missing fail-first gateway/delivery contracts**

Required behaviors:

```text
test_delivery_rejects_unselected_or_stale_artifact:
  a manifest selected for run-new rejects an artifact stamped run-old.
test_restart_does_not_redeliver_committed_media:
  a committed delivery ledger row produces zero sends after restart/replay.
test_slack_visual_reference_is_bound_to_current_thread:
  a reference uploaded in thread-A is absent from thread-B context.
test_cron_no_agent_job_honors_configured_workdir:
  a no-agent fixture prints the configured temp workdir, not the repo root.
test_readiness_reports_setup_required_separately_from_product_failure:
  a missing selected-provider credential is setup_required; an unselected
  provider credential is absent from the report.
```

Use deterministic fixture paths and fake Slack clients; no live tokens in tests.

- [ ] **Step 2: Run focused tests and verify expected failures**

```bash
scripts/run_tests.sh \
  tests/gateway/test_readiness.py \
  tests/gateway/test_delivery.py \
  tests/gateway/test_delivery_ledger.py \
  tests/gateway/test_restart_redelivery_dedup.py \
  tests/gateway/test_visual_reference_context.py \
  tests/cron/test_cron_no_agent.py \
  tests/cron/test_script_claim_heartbeat.py \
  tests/tools/test_slack_send_message_media.py -x -vv
```

- [ ] **Step 3: Port only missing behavior into v0.20 surfaces**

Keep the v0.20 delivery ledger, drain, signed webhook, and platform plugin base. Route selected-current artifacts through the ledger producer, bind references to the active Slack thread/session, preserve no-agent cron workdirs/heartbeats, and attribute upload/provider/aesthetic failures to distinct states. Do not restore old gateway or Slack adapter files wholesale.

- [ ] **Step 4: Run the gateway/cron/Slack wave suite**

```bash
scripts/run_tests.sh \
  tests/gateway/test_readiness.py \
  tests/gateway/test_external_drain_control.py \
  tests/gateway/test_delivery*.py \
  tests/gateway/test_restart_* \
  tests/gateway/test_session_state_cleanup.py \
  tests/gateway/test_slack*.py \
  tests/gateway/test_visual_reference_context.py \
  tests/cron/ \
  tests/tools/test_slack_send_message_media.py -q
```

- [ ] **Step 5: Update the manifest/ledger and commit**

```bash
git diff --check
git add gateway cron plugins/platforms/slack tools/send_message_tool.py tests/gateway tests/cron \
  tests/tools/test_slack_send_message_media.py \
  docs/hermes-v0.20-local-port-manifest.md docs/hermes-v0.20-conflict-ledger.md \
  docs/hermes-v0.20-requirement-test-matrix.md
git commit -m "feat: port v0.20 gateway delivery contracts"
```

---

### Task 9: Port Raphael, visual agent, story-video, and ToonFlow through extension boundaries

**Files:**
- Modify: `agent/turn_control.py`
- Modify: `agent/visual/`
- Modify: `tools/visual_agent_tool.py`
- Modify: `tools/visual_package_tool.py`
- Modify only when plugin dispatch requires it: `tools/image_generation_tool.py`, `tools/video_generation_tool.py`
- Modify: `plugins/story_video/`
- Modify: `plugins/toonflow_control/`
- Modify: `scripts/visual_scheduled_self_validation.py`
- Modify: `scripts/smoke_toonflow_control.py`
- Tests: `tests/architecture/test_external_engine_boundaries.py`, `tests/agent/test_turn_control_contract.py`, `tests/visual/`, `tests/tools/test_visual_agent_tool.py`, `tests/tools/test_visual_package_tool.py`, `tests/plugins/story_video/`, `tests/plugins/toonflow_control/`, `tests/scripts/test_visual_scheduled_self_validation.py`, `tests/scripts/test_smoke_toonflow_control.py`

**Interfaces:**
- Consumes: stable v0.20 turn/tool/plugin/delivery hooks from Tasks 7-8.
- Produces: low-coupling external control, natural-language visual routing, image-first video, ranked candidates, geometry preservation, audited learning, story production/QC, and ToonFlow durable control continuity.

- [ ] **Step 1: Lock the architecture boundary before feature ports**

```text
test_external_engines_import_only_public_turn_and_tool_contracts:
  AST-import scan rejects gateway.run and private agent lifecycle imports from
  agent.visual, plugins.story_video, and plugins.toonflow_control.
test_story_video_requests_visual_keyframes_through_registered_tool:
  a fake registered visual tool receives one request per selected shot and no
  direct provider call is observed.
test_toonflow_uses_mcp_or_plugin_contract_not_gateway_internals:
  plugin discovery registers ToonFlow tools while an import scan finds no
  gateway.run dependency.
```

Run:

```bash
scripts/run_tests.sh tests/architecture/test_external_engine_boundaries.py -x -vv
```

Expected: failures identify direct imports or missing public seams before bulk porting.

- [ ] **Step 2: Port Raphael/external turn control first**

Preserve goal/evidence/routing/review/bounded-correction inputs and outputs through `agent/turn_control.py`; keep Raphael implementation/config/runtime state external. Run:

```bash
scripts/run_tests.sh tests/agent/test_turn_control_contract.py tests/architecture/test_external_engine_boundaries.py -q
```

- [ ] **Step 3: Port the visual agent and provider-independent contracts**

Preserve these tested invariants:

```text
natural request -> visual handoff;
source candidates -> ranked selected image -> video animation;
one selected source image per shot;
source dimensions -> packaging geometry;
provider health != aesthetic judgment;
selected-current artifact only -> delivery manifest;
learning mutation requires confidence, rollback condition, and audit evidence.
```

Run:

```bash
scripts/run_tests.sh tests/visual/ tests/tools/test_visual_agent_tool.py \
  tests/tools/test_visual_package_tool.py tests/scripts/test_visual_scheduled_self_validation.py -q
```

- [ ] **Step 4: Port story-video through the visual/tool contract**

Preserve planning, shot/source manifests, narration/voice profiles, render modes, speech alignment, repair planning, editorial/visual QC, release evidence, and current selected delivery. Generated fixtures must be synthetic and deterministic; real media stays local.

```bash
scripts/run_tests.sh tests/plugins/story_video/ tests/tools/test_story_video_provider_guard.py -q
```

- [ ] **Step 5: Port ToonFlow control and run its offline smoke**

```bash
scripts/run_tests.sh tests/plugins/toonflow_control/ tests/scripts/test_smoke_toonflow_control.py -q
.venv/bin/python scripts/smoke_toonflow_control.py --fake-server --no-spend
```

Expected: plugin/tool/MCP discovery and durable-monitor continuation pass without contacting production ToonFlow.

- [ ] **Step 6: Run the complete external-engine wave and commit**

```bash
scripts/run_tests.sh \
  tests/architecture/test_external_engine_boundaries.py \
  tests/agent/test_turn_control_contract.py \
  tests/visual/ tests/tools/test_visual_agent_tool.py tests/tools/test_visual_package_tool.py \
  tests/plugins/story_video/ tests/plugins/toonflow_control/ \
  tests/scripts/test_visual_scheduled_self_validation.py \
  tests/scripts/test_smoke_toonflow_control.py -q
git diff --check
git add agent/turn_control.py agent/visual tools/visual_agent_tool.py tools/visual_package_tool.py \
  tools/image_generation_tool.py tools/video_generation_tool.py plugins/story_video \
  plugins/toonflow_control scripts/visual_scheduled_self_validation.py \
  scripts/smoke_toonflow_control.py tests \
  docs/hermes-v0.20-local-port-manifest.md docs/hermes-v0.20-conflict-ledger.md \
  docs/hermes-v0.20-requirement-test-matrix.md
git commit -m "feat: port external visual and control engines"
```

---

### Task 10: Prove the complete v0.20.0 capability surface and full-suite delta

**Files:**
- Modify as tests require: `tests/upgrade/test_v020_capability_surface.py`
- Modify: `docs/hermes-v0.20-requirement-test-matrix.md`
- Create locally: `~/.hermes/upgrade-evidence/v2026.8.3/candidate/results.json`

**Interfaces:**
- Consumes: fully ported candidate and pristine results.
- Produces: setup-ready/actual-smoke verdicts for v0.20 features and zero unexplained new full-suite failures.

- [ ] **Step 1: Run the static capability-surface test**

```bash
scripts/run_tests.sh tests/upgrade/test_v020_capability_surface.py -vv
```

The test must cover voice/wake command registration, grounded-citations skill, A2A v1.0 plugin, signed outbound webhook API, redirect steering, compression/tool recovery, CLI power commands, and desktop plugin SDK descriptors.

- [ ] **Step 2: Run upstream feature suites**

```bash
scripts/run_tests.sh \
  tests/agent/test_outbound_webhooks.py \
  tests/plugins/test_a2a_phase23.py tests/plugins/test_a2a_plugin.py \
  tests/skills/test_grounded_citations_skill.py \
  tests/tools/test_voice_mode.py tests/tools/test_wake_word.py \
  tests/gateway/test_webhook_signature_rate_limit.py \
  tests/run_agent/test_dropped_tool_call_recovery.py \
  tests/run_agent/test_empty_response_recovery_persistence.py \
  tests/hermes_cli/test_plugins.py -q
```

- [ ] **Step 3: Run static/hygiene/privacy gates**

```bash
.venv/bin/ruff check .
.venv/bin/ty check agent hermes_cli gateway cron tools plugins
git diff --check
git diff --name-only 3c27eb6234bf91b8ceee9e9071591b31e9b148cb..HEAD | \
  grep -E '\.(db|sqlite|jsonl|png|jpe?g|gif|webp|mp3|wav|m4a|mp4|mov)$|(^|/)\.env|cache|ledger' \
  && exit 1 || true
```

Review every flagged path manually; sanitized deterministic fixtures may remain only when the manifest records why they are versionable.

- [ ] **Step 4: Run the full suite and compare with pristine**

```bash
evidence="$HOME/.hermes/upgrade-evidence/v2026.8.3/candidate"
mkdir -p "$evidence"
set +e
scripts/run_tests.sh -j 8 > "$evidence/full-suite.log" 2>&1
printf '%s\n' "$?" > "$evidence/exit-code.txt"
set -e
.venv/bin/python scripts/hermes_upgrade_acceptance.py parse-test-log \
  --log "$evidence/full-suite.log" \
  --exit-code "$evidence/exit-code.txt" \
  --candidate-sha "$(git rev-parse HEAD)" \
  --json "$evidence/results.json"
.venv/bin/python scripts/hermes_upgrade_acceptance.py compare-baseline \
  --pristine "$HOME/.hermes/upgrade-evidence/v2026.8.3/pristine/results.json" \
  --candidate "$evidence/results.json" \
  --candidate-sha "$(git rev-parse HEAD)"
```

Expected: no candidate failure absent from the pristine baseline. Any new failure starts a focused red/green repair on the owning wave; do not weaken the comparator.

- [ ] **Step 5: Validate all versionable upgrade artifacts and commit**

```bash
.venv/bin/python scripts/hermes_upgrade_inventory.py validate-manifest docs/hermes-v0.20-local-port-manifest.md
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-matrix docs/hermes-v0.20-requirement-test-matrix.md
git add tests/upgrade/test_v020_capability_surface.py docs/hermes-v0.20-requirement-test-matrix.md \
  docs/hermes-v0.20-local-port-manifest.md docs/hermes-v0.20-conflict-ledger.md
git commit -m "test: prove complete v0.20 capability surface"
```

---

### Task 11: Rehearse copied-state migration and alternate-profile runtime

**Files:**
- Create: `docs/hermes-v0.20-cutover-runbook.md`
- Create locally: `~/.hermes/upgrade-evidence/v2026.8.3/rehearsal/`
- Modify tests only for reproduced candidate bugs: `tests/hermes_cli/test_config.py`, `tests/docker/test_config_migration.py`, `tests/hermes_cli/test_state_db_guard.py`, `tests/gateway/test_restart_resume_pending.py`, `tests/cron/`, integration tests named by the matrix.

**Interfaces:**
- Consumes: candidate SHA, private backup from Task 1, disposable Hermes home/profile, alternate ports and locks.
- Produces: copied-state open/migrate/restart/resume evidence, representative local workflow smoke results, and exact cutover/rollback commands.

- [ ] **Step 1: Create a private rehearsal home from the backup**

```bash
candidate_sha=$(git rev-parse HEAD)
rehearsal="$HOME/.hermes/upgrade-evidence/v2026.8.3/rehearsal/$candidate_sha"
mkdir -p "$rehearsal/home"
HERMES_HOME="$rehearsal/home" .venv/bin/hermes import \
  "$HOME/.hermes/upgrade-evidence/v2026.8.3/preflight/hermes-pre-upgrade-backup.zip" \
  --force
```

Expected: restore targets only the disposable directory. Never point this command at the live `~/.hermes` root.

- [ ] **Step 2: Validate config and state before starting a process**

```bash
HERMES_HOME="$rehearsal/home" .venv/bin/hermes doctor > "$rehearsal/doctor.txt" 2>&1
.venv/bin/python scripts/hermes_upgrade_acceptance.py prepare-rehearsal \
  --home "$rehearsal/home" --api-port 19091
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-copied-home \
  "$rehearsal/home" > "$rehearsal/copied-home-validation.txt"
```

Expected: copied state opens, schema/migrations are classified, live files remain byte-identical to Task 1 checksums.

- [ ] **Step 3: Start candidate gateway on an alternate profile and port**

```bash
HERMES_HOME="$rehearsal/home" \
API_SERVER_PORT=19091 \
HERMES_GATEWAY_LOCK_DIR="$rehearsal/locks" \
.venv/bin/hermes gateway run --force > "$rehearsal/gateway.log" 2>&1 &
echo $! > "$rehearsal/gateway.pid"
```

`prepare-rehearsal` must disable every copied network messaging adapter and
provider live-call path while keeping its schema/configuration present; it must
enable only the loopback API server on port `19091`. Then run readiness,
plugin/tool discovery, restart/resume, cron dry-run, signed webhook against a
loopback receiver, and the matrix's offline provider/Slack/delivery simulations.
Use only alternate ports and the copied home.

- [ ] **Step 4: Run representative local workflow smokes**

```bash
HERMES_HOME="$rehearsal/home" .venv/bin/python -c \
  "from hermes_cli.plugins import discover_plugins; discover_plugins(force=True)"
HERMES_HOME="$rehearsal/home" .venv/bin/python scripts/visual_scheduled_self_validation.py \
  --live-mode off --json --allow-failures > "$rehearsal/visual.json"
HERMES_HOME="$rehearsal/home" .venv/bin/python scripts/smoke_toonflow_control.py \
  --fake-server --no-spend > "$rehearsal/toonflow.json"
```

Also run fixture/offline story-video production, Codex session resume, memory boundary, no-agent cron workdir/heartbeat, Slack current-only delivery simulation, and gateway restart/redelivery dedupe as named in the requirement matrix.

- [ ] **Step 5: Stop the alternate gateway and validate rehearsal evidence**

```bash
kill "$(cat "$rehearsal/gateway.pid")"
wait "$(cat "$rehearsal/gateway.pid")" || true
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-rehearsal "$rehearsal"
```

Expected: no live PID, lock, port, database, config, cron job, Slack channel, or provider state was changed.

- [ ] **Step 6: Write the exact cutover and forward-rollback runbook**

Include: accepted/candidate SHA fields; backup path/checksum; drain/stop commands; fork-local PR gate; protected-ref unlock/push/re-lock/readback; `local/main` and `runtime/current` fast-forwards; editable reinstall/check; launchd restart; PID/command inspection; live matrix; failure signals; reviewed revert/hotfix path. Explicitly forbid routine rewind/force-push rollback.

- [ ] **Step 7: Validate and commit the runbook**

```bash
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-runbook docs/hermes-v0.20-cutover-runbook.md
git diff --check
git add docs/hermes-v0.20-cutover-runbook.md docs/hermes-v0.20-requirement-test-matrix.md
git commit -m "docs: add v0.20 cutover and rollback runbook"
```

---

### Task 12: Review, push the upgrade branch, and obtain fork-local acceptance

**Files:**
- No new production files by default.
- Modify only defects found during review, with focused regression tests.

**Interfaces:**
- Consumes: candidate with green Tasks 3-11 and no private evidence in Git.
- Produces: explicit origin branch, fork-local PR to `local/main`, required CI pass, reviewed accepted SHA.

- [ ] **Step 1: Perform final requirement and privacy review**

```bash
git status --short --branch
git log --oneline 3c27eb6234bf91b8ceee9e9071591b31e9b148cb..HEAD
git diff --check 3c27eb6234bf91b8ceee9e9071591b31e9b148cb..HEAD
.venv/bin/python scripts/hermes_upgrade_inventory.py validate-manifest docs/hermes-v0.20-local-port-manifest.md
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-matrix docs/hermes-v0.20-requirement-test-matrix.md
```

Review the actual diff in separate author/reviewer passes. Any issue becomes a focused failing test and minimal fix before continuing.

- [ ] **Step 2: Verify branch protections and PR target before pushing**

```bash
git branch --show-current
python3 scripts/hermes_branch_governance.py validate-branch upgrade/v2026.8.3
gh api repos/EndeavorYen/hermes-agent/branches/local/main/protection > \
  "$HOME/.hermes/upgrade-evidence/v2026.8.3/local-main-protection.before.json"
```

Expected: current branch is `upgrade/v2026.8.3`; `local/main` is protected and remains the fork default/PR base.

- [ ] **Step 3: Push the exact named branch to origin**

```bash
git push origin \
  refs/heads/upgrade/v2026.8.3:refs/heads/upgrade/v2026.8.3
```

Do not use `git push origin HEAD` and do not push to `upstream`.

- [ ] **Step 4: Open the fork-local PR and wait for required CI/review**

```bash
gh pr create \
  --repo EndeavorYen/hermes-agent \
  --base local/main \
  --head upgrade/v2026.8.3 \
  --title "upgrade: Hermes Agent v0.20.0" \
  --body-file docs/hermes-v0.20-cutover-runbook.md
gh pr checks --repo EndeavorYen/hermes-agent --watch
```

Expected: PR base is `local/main`, all required checks pass, review is clean, and the accepted PR head SHA equals the locally rehearsed candidate SHA. Do not merge without explicit user approval for promotion/deployment.

---

### Task 13: Promote the accepted SHA and cut over live runtime

**Files:**
- Protected refs only: `local/main`, `runtime/current`, `origin/local/main`, `origin/runtime/current`
- Local evidence: `~/.hermes/upgrade-evidence/v2026.8.3/cutover/<accepted-sha>/`
- Do not edit source during cutover.

**Interfaces:**
- Consumes: explicit user authorization, merged/accepted fork-local PR SHA, green rehearsal, current backup, clean protected worktrees.
- Produces: all accepted/runtime refs, editable install and gateway process at one identical SHA plus live acceptance evidence.

- [ ] **Step 1: Freeze accepted SHA and re-run cutover preconditions**

```bash
accepted_sha=$(git rev-parse upgrade/v2026.8.3)
test "$accepted_sha" = "$(git rev-parse origin/upgrade/v2026.8.3)"
git -C /Users/simon/.hermes/hermes-agent status --short
git -C /Users/simon/.hermes/hermes-agent/.worktrees/hermes-v2026.7.7.2-runtime status --short
.venv/bin/python scripts/hermes_upgrade_acceptance.py validate-rehearsal \
  "$HOME/.hermes/upgrade-evidence/v2026.8.3/rehearsal/$accepted_sha"
```

Expected: both protected worktrees are clean and rehearsal evidence belongs to the exact accepted SHA.

- [ ] **Step 2: Promote accepted history to `local/main` through the approved PR result**

```bash
cd /Users/simon/.hermes/hermes-agent
git fetch origin local/main
git merge --ff-only origin/local/main
test "$(git rev-parse local/main)" = "$accepted_sha"
```

If PR merge policy produces a different accepted SHA, rerun candidate comparison and rehearsal at that exact SHA before cutover.

- [ ] **Step 3: Drain and stop the live gateway**

```bash
hermes gateway stop
hermes gateway status
```

Expected: no active turn or delivery is abandoned; stop evidence is recorded locally.

- [ ] **Step 4: Fast-forward the runtime pointer and confirm editable install**

```bash
runtime=/Users/simon/.hermes/hermes-agent/.worktrees/hermes-v2026.7.7.2-runtime
git -C "$runtime" fetch origin local/main
git -C "$runtime" merge --ff-only local/main
test "$(git -C "$runtime" rev-parse runtime/current)" = "$accepted_sha"
cd "$runtime"
unset VIRTUAL_ENV UV_PROJECT_ENVIRONMENT PYTHONPATH
uv sync --extra all --frozen
"$runtime/.venv/bin/hermes" gateway install --force --no-start-now
uv pip show --python "$runtime/.venv/bin/python" hermes-agent
```

Expected: editable project location is the runtime worktree and version is 0.20.0.

- [ ] **Step 5: Restart launchd gateway and prove process truth**

```bash
"$runtime/.venv/bin/hermes" gateway start
"$runtime/.venv/bin/hermes" gateway status
launchctl print "gui/$(id -u)" | grep -A20 -i hermes
```

Record PID, command, cwd/editable path, startup time, and accepted SHA. No stale service-definition warning is allowed.

- [ ] **Step 6: Run the live acceptance matrix**

Run, in order: gateway readiness; configured provider minimal prompt; Slack mention/reply; native current-media upload and dedupe; non-destructive cron fire/heartbeat; memory/session resume; external turn-control/Raphael probe; one bounded image-first visual smoke with artifact observation; story-video fixture or bounded live smoke as authorized; ToonFlow control smoke; safe v0.20 webhook/redirect/plugin/voice setup checks. Record attempts, failures, selected artifacts, and provider/setup classifications locally.

- [ ] **Step 7: Push and re-lock the exact protected runtime pointer**

Follow the runbook's recorded unlock window, then:

```bash
git -C "$runtime" push origin \
  refs/heads/runtime/current:refs/heads/runtime/current
test "$(git ls-remote origin refs/heads/runtime/current | awk '{print $1}')" = "$accepted_sha"
```

Immediately restore protection and save the protection readback. Confirm:

```bash
test "$(git rev-parse local/main)" = "$accepted_sha"
test "$(git rev-parse origin/local/main)" = "$accepted_sha"
test "$(git -C "$runtime" rev-parse runtime/current)" = "$accepted_sha"
test "$(git rev-parse origin/runtime/current)" = "$accepted_sha"
```

- [ ] **Step 8: Execute forward rollback if any live gate fails**

Stop new work, preserve the failed evidence, create `hotfix/<area>/<slug>` or a reviewed revert on a topic based on `local/main`, add a focused regression test, pass the relevant suite/PR, promote the new commit to `local/main`, and fast-forward `runtime/current`. Do not rewind or force-push protected refs as routine rollback.

---

### Task 14: Close evidence, archive the release decision, and remove temporary branches safely

**Files:**
- Finalize: `docs/hermes-v0.20-local-port-manifest.md`
- Finalize: `docs/hermes-v0.20-requirement-test-matrix.md`
- Finalize: `docs/hermes-v0.20-cutover-runbook.md`
- Local evidence only: `~/.hermes/upgrade-evidence/v2026.8.3/cutover/<accepted-sha>/`

**Interfaces:**
- Consumes: completed live matrix and exact SHA equality.
- Produces: final sanitized decision record and clean branch/worktree topology.

- [ ] **Step 1: Mark each manifest and matrix row with final proof**

Use stable test names and local evidence IDs/checksums, not private paths, prompt text, Slack IDs, media, or provider payloads. Every `port-core-required` row retains its exit condition; every `upstream-pr-candidate` remains unpublished.

- [ ] **Step 2: Commit the sanitized final evidence update through a scoped docs topic/PR**

Do not edit `local/main` directly. Create a docs topic from the accepted `local/main`, update the three documents, validate them, and merge through the fork-local PR path.

- [ ] **Step 3: Verify no caller still depends on the temporary upgrade worktree**

```bash
branch=upgrade/v2026.8.3
git branch -vv --list "$branch"
git ls-remote --heads origin "$branch"
gh pr list --repo EndeavorYen/hermes-agent --head "$branch" --state all
gh pr list --repo NousResearch/hermes-agent --head "EndeavorYen:$branch" --state all
rg -n 'upgrade-v2026-8-3|upgrade/v2026.8.3' \
  "$HOME/.hermes/config.yaml" "$HOME/.hermes"/*.json \
  /Users/simon/.hermes/docs /Users/simon/.hermes/hermes-agent/scripts || true
```

Expected: no live config, cron, launchd, script, or docs caller uses the temporary worktree; the fork-local PR is merged/closed and no upstream PR exists.

- [ ] **Step 4: Remove the temporary worktree and branch through governance**

```bash
git -C /Users/simon/.hermes/hermes-agent worktree remove \
  /Users/simon/.hermes/hermes-agent/.worktrees/upgrade-v2026-8-3
git -C /Users/simon/.hermes/hermes-agent branch -d upgrade/v2026.8.3
git -C /Users/simon/.hermes/hermes-agent push origin --delete upgrade/v2026.8.3
git -C /Users/simon/.hermes/hermes-agent worktree prune
```

Expected: `local/main` and `runtime/current` remain at the accepted SHA; no unported work remains. If any unmerged work exists, archive it under the governance-approved annotated-tag procedure before deletion.

---

## Execution Gates Summary

| Gate | Required proof | Stop condition |
| --- | --- | --- |
| Preflight | clean role refs, exact tag SHA, >=15 GiB, healthy launchd, backup checksum | moved baseline, dirty protected tree, stale service, unsafe storage |
| Pristine | full v0.20 suite plus reproducible normalized exceptions | incomplete results or non-reproducible exception |
| Classification | every live contract/caller classified exactly once | missing caller, test, runtime proof, privacy rule, or core exit condition |
| Each port wave | fail-first focused contract, minimal port, green wave suite | new regression or whole-file old implementation restore |
| Candidate | static/hygiene/privacy, v0.20 capability suite, full-suite delta | any unexplained failure or private/generated artifact in diff |
| Rehearsal | copied-state migration, alternate locks/ports/profile, representative workflows | live-state mutation, migration error, restart/resume/delivery failure |
| Promotion | clean review, fork-local CI, explicit user approval, exact accepted SHA | PR target mismatch, SHA drift, missing approval |
| Cutover | SHA equality, editable path, launchd PID/command, live matrix | continuity, correctness, privacy, provider-routing, or delivery regression |
| Cleanup | final evidence, no worktree callers, no unported work | open PR, dirty worktree, remaining caller or unmerged change |

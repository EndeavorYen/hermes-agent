# Raphael Edition Upgrade and Intelligence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a fail-closed Raphael Edition upgrade transaction, a plugin-ready runtime API, evidence-labelled strategy outcomes, and a shadow-only Opportunity Engine.

**Architecture:** A versioned `agent.raphael.runtime_api` facade isolates the bundled plugin from private Hermes modules. Pure upgrade, decision-outcome, and opportunity modules hold deterministic contracts; CLI and runtime adapters provide host effects at the edges.

**Tech Stack:** Python 3.11, dataclasses, pathlib, JSON/YAML, argparse, pytest, Ruff.

## Global Constraints

- First release supports the machine-local macOS launchd runtime only.
- Provider, cron mutation, tool installation, public delivery, memory, and skills are never changed by upgrade.
- Every upgrade phase fails closed and rollback failure is reported separately.
- Opportunity Engine is shadow-only; it cannot execute or notify.
- R2 is prepare-only and R3 always requires explicit approval.
- No new third-party dependency.

---

### Task 1: Versioned Runtime API Facade

**Files:**
- Create: `agent/raphael/runtime_api.py`
- Modify: `plugins/raphael/__init__.py`
- Test: `tests/agent/test_raphael_runtime_api.py`
- Test: `tests/plugins/test_raphael_plugin.py`

**Interfaces:**
- Produces: `RAPHAEL_RUNTIME_API_VERSION`, `RaphaelVersionContract`, `current_version_contract()`, and facade lifecycle/status functions.
- Consumes: existing lifecycle, observer, state, status, and evolution functions.

- [ ] Write failing tests asserting version compatibility rejects unsupported runtime API/state schema and the plugin imports only `agent.raphael.runtime_api` plus standard plugin context.
- [ ] Run `python -m pytest tests/agent/test_raphael_runtime_api.py tests/plugins/test_raphael_plugin.py -q` and confirm missing-facade failures.
- [ ] Implement the immutable version contract and facade functions; rewrite plugin imports through the facade.
- [ ] Re-run the focused tests and confirm pass.

### Task 2: Upgrade Transaction and CLI

**Files:**
- Create: `agent/raphael/upgrade.py`
- Modify: `hermes_cli/raphael_lifecycle.py`
- Modify: `hermes_cli/subcommands/raphael.py`
- Test: `tests/agent/test_raphael_upgrade.py`
- Test: `tests/hermes_cli/test_raphael_lifecycle.py`

**Interfaces:**
- Consumes: `RaphaelVersionContract` and injected `UpgradeHost` operations.
- Produces: `UpgradeManifest`, `UpgradeReport`, `run_upgrade_transaction()`, `rollback_upgrade()`, and CLI actions `upgrade`, `rollback`, `version`.

- [ ] Write failing happy-path, `--check`, `--dry-run`, incompatible manifest, digest mismatch, phase failure, successful rollback, and rollback-failure tests.
- [ ] Run `python -m pytest tests/agent/test_raphael_upgrade.py tests/hermes_cli/test_raphael_lifecycle.py -q` and confirm missing-upgrader failures.
- [ ] Implement pure manifest validation and transaction phases with injected host effects and stable JSON-safe reports.
- [ ] Wire CLI parsers and lifecycle rendering without changing existing install/enable behavior.
- [ ] Re-run focused tests and confirm all fault classes pass.

### Task 3: Structured Strategy and Outcome Ledger

**Files:**
- Create: `agent/raphael/outcomes.py`
- Modify: `agent/raphael/kernel.py`
- Modify: `agent/raphael/state.py`
- Test: `tests/agent/test_raphael_outcomes.py`
- Test: `tests/agent/test_raphael_kernel.py`

**Interfaces:**
- Produces: `StrategyCandidate`, `DecisionOutcome`, `append_outcome()`, `summarize_outcomes()`, candidate serialization, and explicit confidence source.
- Consumes: existing `RaphaelTurnDecision` and Raphael state locking/path conventions.

- [ ] Write failing tests for malformed candidate types/enums/non-finite numbers, heuristic confidence labelling, privacy-safe outcome persistence, and correction/reopen summaries.
- [ ] Run the two focused test files and confirm failures for missing contracts.
- [ ] Implement strict immutable contracts, bounded numeric normalization, append-only JSONL persistence, and decision serialization fields.
- [ ] Re-run focused tests and confirm pass.

### Task 4: Goal Graph and Shadow Opportunity Engine

**Files:**
- Create: `agent/raphael/opportunity.py`
- Modify: `agent/raphael/models.py`
- Modify: `agent/raphael/state.py`
- Modify: `agent/raphael/status.py`
- Test: `tests/agent/test_raphael_opportunity.py`
- Test: `tests/agent/test_raphael_state.py`
- Test: `tests/agent/test_raphael_status.py`

**Interfaces:**
- Produces: `GoalNode`, `Opportunity`, `OpportunityPolicy`, `detect_opportunities()`, `record_shadow_opportunities()`.
- Consumes: active mission, paused goal summaries, blockers, proof state, timestamps, and local policy flags.

- [ ] Write failing tests for stale mission, resolved blocker, recurring failure, deduplication/cooldown, expiry, R0-R3 classification, and a hard assertion that shadow mode has no executor/notifier callback.
- [ ] Run focused tests and confirm missing-engine failures.
- [ ] Implement pure detection/scoring plus privacy-safe shadow persistence and bounded status summaries.
- [ ] Re-run focused tests and confirm pass.

### Task 5: Release-Quality Gate and Documentation

**Files:**
- Create: `scripts/raphael_edition_release_gate.py`
- Create: `tests/scripts/test_raphael_edition_release_gate.py`
- Modify: `docs/raphael-mode.md`
- Modify: `docs/raphael-release-candidate.md`
- Modify: `plugins/raphael/plugin.yaml`

**Interfaces:**
- Consumes: upgrade, runtime API, outcome, opportunity, package-install, Codex-review, and Grok-review evidence.
- Produces: fail-closed `raphael.edition_release.v1` JSON and a scoped public claim.

- [ ] Write failing tests for missing/malformed/stale evidence, rollback failure, non-shadow opportunity mode, review failure, and passing evidence.
- [ ] Run the gate tests and confirm missing-script failures.
- [ ] Implement the deterministic validator and update operator docs/manifest version.
- [ ] Run gate tests, all focused Raphael tests, Ruff, and `git diff --check`.

### Task 6: Production Evidence, Reviews, PR, and Deployment

**Files:**
- Runtime-only evidence under `~/.hermes/raphael/release/` (not committed).

**Interfaces:**
- Consumes: committed topic diff and every deterministic gate.
- Produces: fresh package smoke, Codex review, Grok Build review, CI result, merge acceptance, and runtime deployment evidence.

- [ ] Run the fresh wheel/package lifecycle smoke and focused/full relevant test suites.
- [ ] Run Codex self-review; fix every critical/important finding with a failing regression test.
- [ ] Send the unpublished diff/spec to Grok Build under the user's standing authorization; fix and repeat until pass.
- [ ] Push the exact topic refspec, open a PR to `local/main`, and wait for all GitHub checks.
- [ ] Merge only after all gates pass; fast-forward local `local/main` from origin.
- [ ] Fast-forward `runtime/current`, restart gateway, run live provider/Raphael smoke, then unlock/push/relock the exact remote runtime pointer.

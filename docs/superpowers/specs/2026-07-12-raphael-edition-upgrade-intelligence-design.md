# Raphael Edition Upgrade and Intelligence Design

## Objective

Turn the machine-local Hermes fork into a reliable Raphael Edition with one
operator command, while moving Raphael toward a separately installable plugin.
The same release adds evidence-calibrated decision records and a governed,
shadow-only opportunity engine. It does not grant new mutation authority.

## Operator Contract

The primary entrypoint is `hermes raphael upgrade`. It runs preflight,
compatibility resolution, snapshot, staged activation, state migration,
gateway restart, doctor and smoke verification as one transaction. The current
runtime is committed only after every gate passes. Any failure produces a
classified failure, restores the snapshot, and restarts the previous runtime.

Supporting commands are:

- `hermes raphael upgrade --check`
- `hermes raphael upgrade --dry-run`
- `hermes raphael rollback`
- `hermes raphael version`

Upgrade never changes the configured provider, enables cron mutation, installs
tools, enables public delivery, or overwrites user memory and skills.

## Package Boundaries

`agent.raphael.runtime_api` is the versioned facade between Hermes and Raphael.
The bundled plugin imports only explicit facade operations for observation,
lifecycle, status, skill summary, and shadow-opportunity scanning. It does not
receive raw config loaders or private Hermes functions through re-exports.
Planning, finalization, post-turn review, and migration remain core-owned until
a real external consumer requires versioned hooks; they are not falsely
advertised as v1 plugin APIs.

Compatibility is represented by `RaphaelVersionContract`:

```yaml
raphael_version: 1.0.0
runtime_api: 1
requires_hermes: ">=2026.7.7.2,<2026.8"
state_schema: 2
```

Unsupported Hermes versions, runtime API versions, state schemas, or malformed
release manifests fail closed before activation.

## Upgrade Transaction

The upgrader is a deterministic state machine with injectable host operations.
It records every phase and rollback action in a privacy-safe JSON report.
Release sources are local bundled-activation plans in the first version;
remote package download and signature verification are deferred until a signed
release channel exists. The activation plan is strict JSON bound to the
manifest's Raphael, runtime API, and state-schema versions. `stage` materializes
that verified plan in an isolated temporary directory and `migrate` writes the
state-schema marker after snapshot. No phase reports pass without executing its
defined v1 responsibility.

The phases are `preflight`, `resolve`, `stage`, `snapshot`, `migrate`,
`activate`, `verify`, and `commit`. A failed phase enters `rollback`; rollback
failure is reported distinctly and never presented as a successful recovery.
Config and Raphael state restore as one consistency boundary: a prepare or
swap failure restores the pre-rollback live pair. A completed filesystem
restore whose gateway restart or smoke fails is reported as
`restored_unverified`, not as destructive restore failure.

## Decision Intelligence

Deterministic permission, safety, and proof rules remain authoritative. The
turn decision gains structured candidate strategies, selection rationale,
cost, risk, reversibility, confidence source, deadline and resume condition.
An optional structured planner may supply candidates, but malformed planner
output is rejected and deterministic routing remains the safe fallback.

Confidence is labelled `heuristic`, `planner`, or `calibrated`; it is never
presented as empirically calibrated unless an outcome sample exists. A
privacy-safe outcome ledger records completion, correction, reopen, proof,
latency and cost signals so future policy evaluation can compare a champion
with shadow challengers.

The foreground mission remains the sole active focus. Paused mission summaries
and dependencies are recorded as a goal graph without granting background
mutation rights.

## Governed Proactivity

The Opportunity Engine detects stale missions, resolved blockers, recurring
failures, sufficient evidence, runtime anomalies and low-risk preparation
work. It scores user value, confidence, urgency, interruption cost, risk,
estimated cost and expiry. The first release is shadow-only: it records what it
would recommend and never executes or notifies from the engine.

Risk levels are:

- R0: observe, classify and organize evidence.
- R1: read-only research, diagnosis and status checks.
- R2: prepare drafts, patches, plans and candidate artifacts.
- R3: external publication, credentials, money, production mutation and
  irreversible actions.

Current local policy remains unchanged: cron mutation, tool installation and
public delivery stay disabled. R2 remains prepare-only and R3 always requires
explicit approval.

## Metrics and Release Gate

The outcome ledger supports first-pass completion, correction, reopen, proof
false-positive, stale-mission recovery, suggestion acceptance, interruption
rejection, latency and cost metrics. No target is claimed until enough live
samples exist.

Release requires focused unit tests, malformed-input tests, transaction fault
injection, replay compatibility, fresh package lifecycle smoke, full relevant
tests, Ruff, diff hygiene, Codex review, Grok Build review, GitHub CI and a live
canary. Failed gates keep the change on the topic branch or in shadow mode.

## Rollout

1. Ship transaction, version contract, snapshot and rollback primitives.
2. Route the bundled plugin through the runtime API facade.
3. Add structured strategy and outcome contracts without changing safety.
4. Add Opportunity Engine shadow records.
5. Run canary and collect metrics before considering R0/R1 execution.
6. Extract a standalone repository only after the runtime API is stable.

## Non-goals

- Remote unsigned self-update.
- Automatic durable policy rewriting.
- Automatic R2 or R3 mutations.
- Linux/systemd upgrade support in the first release.
- Claiming that a control layer increases the underlying model's raw IQ.

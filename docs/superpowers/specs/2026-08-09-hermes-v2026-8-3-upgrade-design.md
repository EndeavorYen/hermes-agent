# Hermes v0.20.0 Complete Local Upgrade Design

**Date:** 2026-08-09

**Upstream release:** `v2026.8.3` / Hermes Agent v0.20.0, commit
`3c27eb6234bf91b8ceee9e9071591b31e9b148cb`

**Accepted and live baseline:** `local/main` and `runtime/current` at
`6d7ede761`

## Goal

Upgrade the machine-local Hermes deployment to the complete upstream v0.20.0
release while preserving every local capability that still has a current live
contract. Replace local implementations with verified upstream equivalents when
possible, rewrite local behavior against v0.20.0 extension points when that is
safer than retaining a core patch, and keep a core patch only when no adequate
extension point exists.

The upgrade is complete only when the upstream v0.20.0 capability surface is
still present, every current local workflow has a documented keep, migrate, or
retire decision backed by current evidence, and the accepted commit passes the
required repository, copied-state, rehearsal, and live-runtime gates.

## Current Evidence and Risk

- GitHub's release API identifies `v2026.8.3`, published 2026-08-03, as the
  newest non-draft, non-prerelease Hermes release.
- The accepted and live repositories currently share SHA `6d7ede761`; the live
  editable install reports Hermes Agent `0.19.0` and points to the
  `runtime/current` worktree.
- The current local history and v0.20.0 share upstream commit
  `9de9c25f620ff7f1ce0fd5457d596052d5159596` (`v2026.7.7.2`) as their merge
  base. From that base, local history has 264 commits and v0.20.0 has 5,719.
- Local changes touch 2,263 paths, upstream v0.20.0 changes touch 5,891 paths,
  and 1,970 paths overlap. The overlap is about 87% of local changed paths, so a
  direct merge or rebase would make semantic regressions difficult to detect.
- `hermes gateway status` confirms launchd supervision but reports that the
  service definition is stale relative to the current install. This is a
  pre-upgrade baseline issue that must be investigated and resolved or
  explicitly waived before cutover.

## Chosen Strategy

Use a clean upstream rebuild. Create `upgrade/v2026.8.3` from the exact peeled
release tag, establish a pristine v0.20.0 macOS baseline in an isolated
environment, and then migrate local contracts onto that branch in evidence-
gated waves.

Do not merge or rebase `local/main` into the release branch. Do not deploy the
v0.19.1 intermediate tag. v0.19.1 may be used as a read-only comparison point
when it helps identify whether an upstream replacement entered before or during
the v0.20.0 window.

## Branch and Environment Topology

The promotion path is one-way:

```text
upstream v2026.8.3 tag
  -> upgrade/v2026.8.3 isolated worktree
  -> focused review and test gates
  -> fork-local PR and required CI
  -> local/main at the accepted SHA
  -> runtime/current fast-forwarded to the identical SHA
```

The upgrade worktree uses its own `uv` environment. It must not reuse or mutate
the shared live venv. `local/main` and `runtime/current` remain unchanged while
the candidate is developed and rehearsed.

No upstream issue or pull request is authorized by this design. Generic fixes
may be recorded as `upstream-pr-candidate`, but publication is a separate user
decision.

## Required Artifacts

The upgrade produces the following versionable artifacts:

1. A v0.20.0 local port manifest that inventories current local behavior, live
   callers, upstream replacements, retained implementation, tests, runtime
   evidence, exit conditions, and privacy disposition.
2. A conflict and upstream-equivalence ledger for every overlapping core path
   that affects a live contract.
3. A pristine v0.20.0 macOS test baseline with upstream failures separated from
   candidate regressions.
4. A requirement-to-test matrix for repository, copied-state, alternate-profile
   rehearsal, and live-runtime gates.
5. A cutover evidence record containing accepted SHA, runtime SHA, editable
   install path, gateway PID/command, smoke results, and protection readback.
6. A rollback record naming the state backup, revert or hotfix path, and the
   operator-visible failure signals that trigger it.

Private prompts, credentials, state databases, generated media, provider
responses, Slack payloads, cache contents, and runtime ledgers remain local and
must not enter commits or PR artifacts.

## Local Delta Classification

Every current local behavior must receive exactly one classification:

| Classification | Required decision |
| --- | --- |
| `discard` | Prove the behavior is unused, obsolete, or non-product residue. Record the evidence and confirm that no config, job, script, tool name, runtime data, or documentation still calls it. |
| `upstream-equivalent` | Prove equivalent or better behavior in v0.20.0 code, documentation, tests, and runtime wiring. Migrate every local caller before removing compatibility code. |
| `port-as-config/plugin/skill` | Re-express local policy through v0.20.0 configuration, provider profiles, plugins, skills, or external engine contracts without altering core. |
| `port-core-required` | Retain the smallest core seam only when a current live contract exists, v0.20.0 lacks an adequate extension point, a focused test proves the behavior, and an exit condition is recorded. |
| `upstream-pr-candidate` | Isolate a generic Hermes bugfix from local policy, record duplicate-search and privacy requirements, but do not publish it during this upgrade. |

Classification is performed on final behavior and live callers, not by blindly
replaying commits. The v0.19 port manifest is historical input, not authority:
v0.20.0 can make earlier decisions obsolete.

## Migration Waves

### Wave 0: Freeze and prove the current baseline

Record branch and runtime SHAs, worktree ownership, editable install location,
gateway supervision, provider selections, enabled plugins, cron definitions,
active goals, copied state schema, and current workflow smoke results. Resolve
the stale launchd service definition before claiming a clean baseline. Capture
state and configuration backups without committing private contents.

### Wave 1: Establish pristine v0.20.0

Create the exact-tag upgrade branch and an isolated `uv` environment. Install
the supported development and runtime extras using the release lockfile. Run
the upstream test wrapper and record platform-specific baseline failures before
any local port. Verify basic CLI startup, plugin discovery, config parsing, and
gateway startup under a disposable profile and alternate port.

### Wave 2: Governance, configuration, providers, plugins, and skills

Port local branch guards, CI routing, privacy gates, provider profiles, durable
skills, and operator configuration first. Prefer v0.20.0's plugin SDK,
configuration schemas, and bundled tool surfaces. Preserve the configured
OpenAI Codex and xAI routes and ensure unselected fallback providers do not
become false setup blockers.

### Wave 3: Core agent, memory, context, and turn lifecycle

Audit Codex transport/app-server behavior, request and tool normalization,
context compression, memory durability, goal continuation, approvals,
redirects, turn finalization, and verification evidence. Adopt v0.20.0's
compression, redirect, tool-recovery, and approval mechanisms as the base.
Retain local code only for contracts that remain unfulfilled after caller
migration.

### Wave 4: Gateway, cron, Slack, and delivery

Adopt v0.20.0 gateway readiness, drain, delivery-ledger, monitoring, profile
routing, and outbound-webhook surfaces. Preserve current cron execution and
heartbeat behavior, Slack mention/reply handling, selected native-media upload,
deduplication, current-only artifact delivery, visual reference intake, and
restart/session continuity. Signed outbound webhooks remain fully available and
receive a setup-ready smoke with a local test receiver.

### Wave 5: Raphael, external control, visual, story-video, and ToonFlow

Keep the external control and visual engines as explicit extension boundaries.
Rebase Raphael's goal, evidence, routing, review, and bounded-correction
contracts on v0.20.0 turn and tool lifecycle hooks. Preserve natural-language
visual routing, image-first video, candidate ranking, geometry, provider-failure
attribution, selected-current delivery, story planning/narration/render/QC, and
ToonFlow control continuity. Generated artifacts and provider traces remain
outside Git.

### Wave 6: Complete v0.20.0 capability acceptance

Prove that local ports did not remove or shadow v0.20.0 voice and wake-word
surfaces, grounded citations and fact checking, A2A v1.0, signed outbound
webhooks, redirect steering, improved compression and tool recovery, CLI power
commands, and the desktop plugin SDK. Features requiring credentials, audio
hardware, peers, or external endpoints must be setup-ready and fail with a
specific prerequisite classification. Features that can be exercised safely on
this machine receive an actual smoke.

### Wave 7: Candidate rehearsal and promotion

Run a candidate gateway under a disposable profile, copied state, isolated
locks, and alternate ports. Rehearse config and state migration, restart and
resume, cron, plugin/tool discovery, and representative local workflows without
touching live state. After repository review and CI pass, promote the accepted
SHA to `local/main`, drain live work, fast-forward `runtime/current` to the
identical SHA, confirm or reinstall the editable package, restart the
launchd-supervised gateway, and run the live acceptance matrix. Push protected
role refs only through the documented unlock, exact named-ref push, re-lock, and
readback sequence.

## Verification Model

Each retained behavior follows TDD: write or update the smallest contract test,
confirm that it fails on pristine v0.20.0 for the expected missing behavior,
make the smallest migration or port, and rerun the focused test. An
`upstream-equivalent` decision instead begins with a passing v0.20.0 test plus a
caller-wiring probe, then removes the obsolete local path and reruns the same
contract.

Verification proceeds through these gates:

1. Static and hygiene: format, lint, types where supported, `git diff --check`,
   secret/privacy path scan, and no unrelated state.
2. Focused contracts: one gate for each retained or migrated local behavior.
3. Wave suites: relevant agent, gateway, cron, plugin, Slack, visual,
   story-video, and integration suites after each wave.
4. Full repository suite: no new failure relative to the pristine v0.20.0
   macOS baseline; every baseline exception is reproduced and classified.
5. Copied-state validation: schema, open/read, config migration, and recovery
   tests against copies, never the live database.
6. Alternate-profile rehearsal: isolated gateway, locks, ports, cron, providers,
   and delivery simulations.
7. Live acceptance: gateway, provider, Slack, cron, memory/session continuity,
   Raphael, visual/story-video, ToonFlow, and safe v0.20.0 feature smokes.

Artifact-quality claims require visual or media evidence. Metadata-only success
does not prove image, video, narration, geometry, motion, or delivery quality.

## Failure Handling and Rollback

An upgrade wave stops when a new candidate failure appears, an upstream
equivalent lacks runtime wiring, copied state cannot be opened safely, private
data enters the diff, or a current local contract has no proven keep/migrate
path. Repair happens on the upgrade branch with a focused regression test; live
branches remain untouched.

Before cutover, create a recoverable state backup and record the old and new
SHAs. After cutover, any correctness, continuity, delivery, privacy, or provider
routing regression triggers a reviewed revert or hotfix promoted through
`local/main` and then fast-forwarded to `runtime/current`. Protected branches
are not routinely rewound or force-pushed.

## Acceptance Criteria

The upgrade is accepted only when all conditions hold:

1. `upgrade/v2026.8.3` is based directly on the exact upstream release tag.
2. Every current local workflow has a complete classification, caller audit,
   decision, test, and exit condition where applicable.
3. No v0.20.0 capability is lost because a local patch overwrote or shadowed
   its implementation or registration.
4. No new full-suite failure exists beyond the recorded pristine v0.20.0 macOS
   baseline.
5. Copied production state and configuration pass migration and recovery gates.
6. Slack, cron, memory/session continuity, configured providers, Raphael,
   visual/story-video, external control, and ToonFlow pass their current live
   contracts.
7. Voice, citations, A2A, webhooks, redirects, compression/tool recovery, CLI
   commands, and desktop plugin SDK are either safely smoke-tested or proven
   setup-ready with explicit prerequisites.
8. The candidate diff contains no private runtime evidence or generated media.
9. Required fork-local review and CI pass against `local/main`.
10. `local/main`, `origin/local/main`, `runtime/current`,
    `origin/runtime/current`, the editable install, and the running gateway all
    resolve to the accepted SHA after cutover.
11. Branch protections are restored and verified, and the temporary upgrade
    branch is removed only after no unported work remains.


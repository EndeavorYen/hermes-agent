# ToonFlow Durable Run Tracking and Continuity v2

Status: Approved design, pending implementation plan

Date: 2026-07-29

Owners:

- ToonFlow owns the creative workflow, project state, shot plan, storyboard, selection decisions, and final production state.
- Hermes is a thin request, tracking, and delivery client.
- `subscription-media-bridge` maps ToonFlow media jobs to subscription-backed providers and returns normalized evidence.

## Decision Summary

The integration will keep ToonFlow as the workflow authority and replace only
provider execution through a low-coupling adapter. Hermes will not write the
story, control individual shots, assemble the film, or call Grok directly.
ToonFlow uses its configured Codex text path for story and production planning;
Hermes only converts the natural request into the control envelope.

Two product defects will be corrected:

1. Long-running ToonFlow jobs will be tracked by a persistent monitor that
   outlives any Codex or Hermes conversation turn, reports honest progress,
   recovers after restart, and delivers the selected artifact exactly once.
2. Multi-shot video will be generated sequentially. Every next shot will use
   the previous selected clip's actual terminal frame as continuity evidence,
   with at most two Grok video candidates per shot and ToonFlow-owned selection.

This work will not modify or publish changes to the ToonFlow source repository.
The integration remains in independently maintained Hermes and media-bridge
components, connected through versioned contracts.

## Problem Statement

### Run tracking

The latest representative run lasted about thirteen minutes, while the
conversation-side execution window ended after about ten minutes. ToonFlow
continued and produced a valid 30-second film, but no independent observer
remained to:

- distinguish "still running" from "stuck";
- update the user after the conversation turn ended;
- select the finished artifact;
- deliver it to Slack;
- resume observation after a process restart.

This creates a misleading user experience: the UI appears stalled even though
the external production is still active, and a completed film can remain
undelivered.

### Visual continuity

The current workflow prepares all storyboard source frames independently before
video generation. A later shot can reference the previous storyboard image,
but it does not use the previous selected video's actual final frame.
Continuity is therefore prompt-only.

The current final assembler normalizes the clips and performs hard
concatenation. It validates technical properties such as duration, dimensions,
frame rate, audio, and packaging, but it does not validate character identity,
wardrobe, pose, props, screen direction, set geometry, or action continuity
across cuts.

Observed defects include:

- a character changing from a close seated/leaning position to standing at the
  far end of the carriage without an establishing action;
- wardrobe, stockings, tie, and body-position drift between adjacent shots;
- seat and carriage geometry changing across the same scene;
- individual shots containing multiple actions and camera changes;
- five-second story intervals mapped to fixed six-second clips;
- abrupt hard cuts without a deliberate transition contract.

These are workflow defects, not defects that should be hidden with a generic
crossfade.

## Goals

- Keep the user-facing trigger natural: a story, outline, or request is enough.
- Return a run identifier immediately and continue tracking after the initiating
  conversation turn ends.
- Report meaningful stages, low-noise heartbeats, terminal failures, and
  successful delivery.
- Recover unfinished observations after gateway, worker, or machine restart.
- Deliver only the current selected film and deliver it exactly once.
- Make every shot begin from a state compatible with the previous selected
  shot's actual ending.
- Generate at most two Grok video candidates per shot and select the most
  continuous valid candidate.
- Regenerate only the failed shot or boundary when possible.
- Preserve ToonFlow's ownership of planning, storyboard, selection, assembly,
  and production state.
- Keep Hermes, ToonFlow integration, and provider bridge independently
  maintainable through narrow versioned interfaces.
- Keep generated media, prompts, provider responses, and private delivery
  metadata local.

## Non-Goals

- Hermes will not become a parallel video director or creative workflow engine.
- Hermes will not directly call Codex, Grok, OpenAI image APIs, or xAI APIs for
  this flow.
- The integration will not add a Grok Web Imagine fallback.
- The integration will not publish changes to the ToonFlow source repository.
- The integration will not use blanket crossfades, frame interpolation, or
  optical flow to conceal incompatible shot states.
- The first release will not redesign every ToonFlow production mode. It covers
  the story-film path used by the external control integration.
- The first release will not attempt unlimited candidate generation or
  unbounded automatic repair.

## System Boundaries

```mermaid
flowchart LR
    U["User request"] --> H["Hermes ToonFlow Control plugin"]
    H --> T["ToonFlow Control Contract"]
    T --> W["ToonFlow workflow and production state"]
    W --> C["Configured Codex text route"]
    W --> A["ToonFlow workflow adapter"]
    A --> B["subscription-media-bridge"]
    B --> I["Configured image provider"]
    B --> G["Grok video provider"]
    I --> B
    G --> B
    B --> A
    A --> W
    T --> M["Durable run monitor"]
    M --> D["Hermes delivery adapter"]
    D --> S["Slack"]
```

### Hermes ToonFlow Control plugin

Responsibilities:

- accept the natural request and submit it through ToonFlow Control Contract
  1.x;
- create a durable tracking record;
- return an immediate acknowledgement with `run_id` and `project_id`;
- expose status and cancellation through the same control contract;
- invoke the existing Hermes delivery adapter after terminal selection.

It must not:

- rewrite the ToonFlow shot plan;
- call providers;
- choose creative candidates;
- modify source images or clips;
- assemble the final film.

### Durable run monitor

The monitor is a companion worker owned by the ToonFlow Control plugin package,
not a Hermes core patch. It is supervised independently of a chat turn and uses
only stable adapter interfaces:

- ToonFlow Control Contract for run state and artifact evidence;
- a plugin-owned tracking store for recovery and idempotency;
- the existing Hermes delivery adapter for native Slack upload.

On this machine it may be supervised as a local service, but supervision is a
deployment choice rather than part of Hermes core.

### ToonFlow workflow and workflow adapter

ToonFlow remains the source of truth for:

- story and shot planning;
- structured continuity state;
- storyboard and reference selection;
- candidate scores and selected candidate;
- assembly intent and final selected artifact.

The external adapter performs transport and provider execution on ToonFlow's
behalf. It must not invent a separate story or silently change the approved
shot graph.

### `subscription-media-bridge`

The bridge:

- accepts provider-neutral image and video jobs;
- maps them to Codex image generation and Grok video generation;
- supports ordered reference images allowed by the provider contract;
- returns normalized artifacts, dimensions, duration, provider identifiers,
  timestamps, and failure classes;
- remains unaware of Slack and Hermes conversation state.

The bridge does not own story planning, shot ordering, candidate selection
policy, or final delivery.

## Versioned Contracts

### Control contract

Existing ToonFlow Control Contract 1.x commands remain the external surface:

- create project/run;
- start production;
- get status;
- cancel run;
- retrieve selected artifact evidence.

New ToonFlow production fields are additive and optional for compatible clients:

```json
{
  "quality_profile": "continuity_v2",
  "candidate_budget_per_shot": 2
}
```

Hermes keeps `delivery_context` in its plugin-owned tracking envelope. It is not
part of the ToonFlow production request and is never passed to ToonFlow or media
providers.

### Provider bridge contract

A video job uses ordered, typed references:

```json
{
  "job_type": "image_to_video",
  "shot_id": "shot-03",
  "prompt": "provider-ready motion instruction",
  "duration_seconds": 6,
  "aspect_ratio": "16:9",
  "references": [
    {
      "role": "identity_anchor",
      "artifact_id": "artifact-character-anchor"
    },
    {
      "role": "previous_terminal_frame",
      "artifact_id": "artifact-shot-02-terminal"
    },
    {
      "role": "scene_camera_anchor",
      "artifact_id": "artifact-shot-03-source"
    }
  ],
  "continuity_contract": {
    "start_state_id": "state-shot-03-start",
    "end_state_id": "state-shot-03-end",
    "transition_intent": "continuous"
  }
}
```

The bridge preserves reference order and records which references the provider
accepted. If a provider limit requires fewer references, the adapter must apply
an explicit deterministic reduction policy and return that decision as
evidence. It must not silently discard continuity references.

## Durable Tracking Design

### Tracking record

The plugin-owned tracking store persists one record per submitted run:

```json
{
  "run_id": "opaque-run-id",
  "project_id": "opaque-project-id",
  "session_key": "opaque-session-key",
  "platform": "slack",
  "target": "opaque-target-id",
  "thread_id": "opaque-thread-id",
  "state": "running",
  "last_stage": "video_generation",
  "stage_progress": {
    "completed": 3,
    "total": 5
  },
  "last_provider_activity_at": "RFC3339 timestamp",
  "selected_artifact_id": null,
  "selected_sha256": null,
  "delivery_state": "pending",
  "delivery_attempts": 0,
  "last_user_update_at": "RFC3339 timestamp",
  "created_at": "RFC3339 timestamp",
  "updated_at": "RFC3339 timestamp"
}
```

Private targets and session identifiers stay in local runtime storage and are
never committed.

### User-visible lifecycle

1. **Immediate acknowledgement**
   - After ToonFlow accepts the request, Hermes replies with the project and run
     identifiers.
   - It states that tracking will continue independently.
2. **Milestone updates**
   - Planning complete.
   - Anchor/storyboard progress.
   - Video candidate progress.
   - Assembly.
   - Quality control.
   - Delivery or actionable failure.
3. **Heartbeat**
   - If no milestone changes for two minutes, the monitor checks both ToonFlow
     and provider activity.
   - A user-visible heartbeat is emitted at most once every five minutes.
   - A heartbeat states the last confirmed stage and activity time. It does not
     invent a percentage or claim that work is progressing without evidence.
4. **Terminal handling**
   - On success, retrieve the selected artifact and its checksum.
   - Validate that the artifact is current, readable, and matches the run.
   - Deliver it once through the native Hermes delivery adapter.
   - Persist the resulting delivery receipt before announcing completion.
5. **Restart recovery**
   - On monitor startup, reload all non-terminal records.
   - Reconcile them with ToonFlow before polling or delivering.
   - If ToonFlow completed while the monitor was offline, perform the normal
     artifact validation and idempotent delivery path.

### Honest state model

Allowed tracking states:

- `accepted`
- `running`
- `delayed`
- `awaiting_retry`
- `assembling`
- `quality_control`
- `completed`
- `delivery_pending`
- `delivered`
- `failed`
- `cancelled`

`delayed` means there is current evidence that no stage or provider activity
has advanced beyond the configured expectation. It does not mean `failed`.

`failed` requires a terminal ToonFlow failure or a bounded recovery policy that
has been exhausted. A conversation timeout is never classified as a production
failure.

### Delivery idempotency

The delivery key is:

```text
platform + target + thread_id + run_id + selected_sha256
```

Before upload, the monitor reserves the key. After upload, it stores the native
delivery receipt. A restarted monitor may reconcile an uncertain attempt, but
must not blindly upload the same selected artifact again.

Only the final selected film is delivered by default. Storyboard images,
terminal frames, rejected candidates, provider links, and diagnostic media are
not included unless explicitly requested.

## Continuity State Model

Every shot has a structured, machine-checkable state contract in ToonFlow:

```json
{
  "shot_id": "shot-03",
  "duration_seconds": 6,
  "start_state": {
    "character_identity": ["woman-01", "man-01"],
    "wardrobe": {
      "woman-01": "wardrobe-lock-woman-01",
      "man-01": "wardrobe-lock-man-01"
    },
    "pose_and_position": {
      "woman-01": "seated-left-leaning-forward",
      "man-01": "seated-right-facing-left"
    },
    "props": ["silver-suitcase-between-seats"],
    "location": "metro-carriage-A",
    "screen_direction": {
      "woman-01": "faces-right",
      "man-01": "faces-left"
    },
    "camera": "medium-two-shot"
  },
  "single_primary_action": "woman raises one hand toward the suitcase",
  "end_state": {
    "pose_and_position": {
      "woman-01": "seated-left-hand-above-suitcase",
      "man-01": "seated-right-facing-left"
    },
    "props": ["silver-suitcase-between-seats"],
    "location": "metro-carriage-A",
    "screen_direction": {
      "woman-01": "faces-right",
      "man-01": "faces-left"
    },
    "camera": "medium-two-shot"
  },
  "transition_intent": "continuous"
}
```

Locked state fields cannot change without an explicit story event in the shot
plan. A shot that intentionally changes position, wardrobe, prop state, or
location must show the causal action or use an explicitly motivated transition.

### Transition intents

- `continuous`: the next shot begins from the previous terminal visual state.
- `motivated_cut`: time, location, or scale changes with an explicit visual or
  narrative motivation.
- `insert_return`: a cutaway to an insert and a return to a compatible master
  state.

The assembler must not infer transition intent from clip filenames or prompt
text.

## Sequential Generation Algorithm

The current all-storyboards-first behavior is replaced for
`quality_profile=continuity_v2`.

1. ToonFlow finalizes the story, cast locks, environment anchor, shot graph, and
   continuity states.
2. ToonFlow creates the source image for shot 1 from the locked anchors.
3. The adapter requests at most two Grok video candidates for shot 1.
4. ToonFlow evaluates both candidates against the shot contract and selects one.
5. The adapter extracts the selected clip's actual terminal frame at a stable
   pre-end timestamp that avoids codec fade or duplicate tail frames.
6. ToonFlow records the terminal frame as evidence and reconciles the observed
   end state with the planned end state.
7. ToonFlow creates the next source image using, in priority order:
   - locked character identity anchor;
   - previous selected terminal frame;
   - current shot scene/camera anchor.
8. The next video candidate request uses the same ordered reference roles and
   the reconciled start state.
9. Steps 4 through 8 repeat until all shots are selected.
10. ToonFlow validates every adjacent boundary before assembly.
11. ToonFlow assembles, performs final quality control, and marks exactly one
    final film as selected.

The reference list must never use a collage or candidate grid as a video source.

### Terminal frame extraction

The selected clip's effective terminal frame is sampled before the encoded end
at a configurable offset, initially 100-250 milliseconds. The extractor:

- ignores trailing black/fade frames;
- rejects duplicate or corrupted frames;
- preserves exact source dimensions and color characteristics;
- records clip checksum, timestamp, and frame checksum;
- exposes the frame only as run-local evidence.

## Candidate Selection and Repair

### Candidate budget

Quality-first mode allows at most two successful Grok candidate artifacts per
shot. Provider transport retries that produce no artifact are governed
separately and cannot silently exceed their own retry limit. Candidate
generation may be parallel within a shot, but shots remain sequential because
the next shot depends on the selected terminal state.

### Hard vetoes

A candidate is ineligible when evidence shows any of the following:

- wrong or materially drifting character identity;
- unexplained wardrobe change;
- incompatible starting pose or position;
- missing, duplicated, or transformed continuity-critical prop;
- incompatible environment geometry;
- reversed screen direction without an intentional crossing event;
- the required primary action is absent or logically impossible;
- multiple conflicting actions prevent a clear end state;
- wrong aspect ratio, unusable crop, corruption, or provider failure.

### Continuity score

Eligible candidates are ranked using artifact evidence:

- start-state match;
- end-state match;
- identity and wardrobe stability;
- prop and environment stability;
- action clarity and causal logic;
- screen-direction and camera continuity;
- motion quality;
- composition and crop;
- transition compatibility with the previous selected clip.

Provider success metadata alone cannot make a candidate pass.

### Bounded repair

If the first candidate fails before the second candidate has been submitted,
ToonFlow may refine the second candidate's instruction using the classified
failure while keeping locked state unchanged. If both candidates fail:

1. ToonFlow classifies the failed dimensions.
2. No third candidate or hidden repair wave is submitted automatically.
3. The run enters `awaiting_retry` or `failed` with
   the exact shot and failed dimensions.

The system must not silently continue with an incompatible candidate merely to
complete the film.

## Shot Design Rules

- The canonical first validation film contains five six-second clips for an
  approximately 30-second result.
- Story and production timelines both use the same six-second shot intervals.
- Each shot has one primary action and one end state.
- A reaction can accompany the primary action, but a shot cannot combine
  several unrelated actions, alternating close-ups, and a new camera move.
- Camera changes are planned as shot boundaries, not improvised inside a single
  provider instruction.
- Any position change large enough to alter spatial logic must be shown or
  motivated.

## Boundary Validation and Assembly

Before assembly, ToonFlow evaluates each adjacent selected pair:

- terminal frame of shot N versus opening frames of shot N+1;
- character identity and wardrobe;
- pose, position, gaze, and screen direction;
- prop state;
- set geometry;
- brightness and color discontinuity;
- action handoff;
- transition intent.

A failed boundary returns to the affected shot selection or repair step. The
assembler receives only approved boundaries.

Assembly behavior is driven by transition intent:

- `continuous`: direct match cut with compatible state.
- `motivated_cut`: direct or brief designed transition only when declared by
  ToonFlow.
- `insert_return`: preserve master-state continuity around the insert.

Continuous scene ambience spans the sequence. Dialogue, Foley, and music may
use J-cuts or L-cuts when ToonFlow plans them, reducing the perceptual shock of
valid visual cuts. Audio does not excuse invalid visual state.

The final technical validator continues to check duration, dimensions, frame
rate, audio, and packaging, but completion additionally requires continuity
boundary evidence.

## Error and Recovery Behavior

- A provider timeout is recorded against its candidate, not the entire run,
  until the shot's bounded candidate/retry policy is exhausted.
- A monitor timeout never causes automatic resubmission of a production run.
- A restarted workflow resumes from the last completed ToonFlow stage and
  selected artifact evidence.
- Partial candidates remain internal and are not delivered.
- If the selected final artifact is missing or fails checksum validation,
  delivery remains pending and the user receives an actionable artifact error.
- Cancellation is propagated through the Control Contract and prevents new
  candidate requests, assembly, and delivery.
- Every terminal failure names the layer:
  `toonflow_plan`, `image_provider`, `video_provider`, `continuity_qc`,
  `assembly`, `artifact_validation`, or `delivery`.

## Persistence and Audit Evidence

Run-local evidence includes:

- ToonFlow run and project identifiers;
- stage transitions;
- shot state contracts;
- provider job identifiers and accepted reference roles;
- candidate artifact identifiers and checksums;
- selected/rejected decisions and failed dimensions;
- terminal frame timestamp and checksum;
- boundary validation results;
- final selected artifact checksum;
- monitor updates and native delivery receipt.

This evidence is local runtime state. Generated images, video, private prompts,
provider responses, user preference traces, Slack identifiers, and delivery
receipts are not committed.

## Testing and Proof Ladder

### Unit tests

- tracking state transitions;
- heartbeat throttling;
- delayed versus failed classification;
- delivery idempotency key and uncertain-attempt reconciliation;
- restart recovery;
- reference ordering and explicit provider-limit reduction;
- continuity state validation;
- candidate hard veto and ranking;
- bounded shot repair;
- terminal-frame extraction edge cases;
- transition-intent mapping.

### Fixture integration tests

- a run that outlives the initiating conversation turn still completes and
  delivers once;
- monitor restart during video generation resumes without re-submitting;
- completion while the monitor is offline is reconciled and delivered once;
- two candidates are associated with the correct shot and only the selected
  candidate feeds the next shot;
- an incompatible wardrobe or position boundary is rejected;
- a provider that accepts fewer references records the deterministic reduction;
- story and clip durations remain aligned at five by six seconds.

### Runtime smoke

- submit through the real Hermes ToonFlow Control plugin;
- observe the persistent tracker process;
- confirm ToonFlow status and artifact retrieval;
- restart the monitor during a non-terminal fixture run;
- verify native Slack delivery using a non-sensitive test artifact;
- verify no duplicate upload after a second reconciliation.

### Live end-to-end quality proof

After all automated tests and code review pass, run the approved five-shot,
approximately 30-second character story through the full ToonFlow flow:

- Hermes submits and tracks only.
- ToonFlow creates and owns the plan and structured shot states.
- ToonFlow uses its configured Codex text route for story and shot planning.
- The existing configured image route creates image anchors through the bridge;
  this design does not change its primary or fallback policy.
- Grok creates up to two video candidates per shot through the bridge.
- ToonFlow selects, validates boundaries, assembles, and marks the final film.
- Hermes delivers only that selected film to Slack.

Live QC must inspect the artifacts, not only provider responses. The evidence
must include:

- a contact sheet of opening and terminal boundary frames;
- a per-boundary continuity result;
- identity, wardrobe, prop, geometry, action, and aspect-ratio observations;
- candidate count, repair count, failure classes, and selected artifacts;
- final film duration and technical validation;
- one native Slack delivery receipt;
- confirmation that no rejected or stale media was delivered.

## Acceptance Criteria

### Tracking

- A submitted run returns `run_id` and `project_id` immediately.
- Tracking continues when the initiating Hermes/Codex turn ends.
- The user receives milestone updates and evidence-based low-noise heartbeats.
- Restarting the monitor does not lose the run or duplicate submission.
- A completed run is selected and delivered without requiring the user to ask
  again.
- The selected film is uploaded once, even after restart or reconciliation.
- Delayed, failed, cancelled, completed, and delivery-failed states are
  unambiguous and actionable.

### Continuity

- Shot N+1 is generated only after shot N has a selected candidate.
- Shot N+1 uses shot N's actual selected terminal frame as a typed reference.
- At most two Grok candidates are generated and evaluated per shot.
- Wrong identity, wardrobe, position, prop, geometry, or screen direction is a
  hard failure unless explicitly motivated by the shot plan.
- Story intervals and provider clips use five consistent six-second shots.
- Each shot has one primary action and a verifiable end state.
- Every adjacent boundary has stored artifact-level QC evidence.
- Assembly cannot mark the film complete while a boundary remains failed.
- The validation film has no unexplained character teleport, wardrobe change,
  prop mutation, set-geometry change, or direction reversal.

### Ownership and coupling

- Hermes has no story-writing, per-shot directing, provider, or assembly logic.
- ToonFlow remains the creative and production source of truth.
- Provider integration is implemented through
  `subscription-media-bridge` contracts.
- No changes are committed or published to the ToonFlow source repository.
- Hermes core does not require a continuity-specific patch.
- Hermes and media bridge can be upgraded independently as long as the
  versioned control and provider contracts remain compatible.

## Rollout and Rollback

1. Implement tracking behind a plugin-owned monitor feature flag and prove
   fixture recovery and idempotency.
2. Implement `continuity_v2` as an opt-in quality profile in the external
   ToonFlow workflow adapter and media bridge.
3. Run fixture integration and runtime smoke.
4. Run one approved live end-to-end quality proof.
5. Compare artifact-level continuity against the last representative film.
6. Make durable monitoring the default after delivery proof.
7. Make `continuity_v2` the default story-film profile only after its live
   quality gate passes.

Rollback is contract-level:

- disable `continuity_v2` to use the prior production profile;
- keep durable tracking enabled unless it is the failing component;
- disable the companion monitor without changing Hermes core;
- retain run records so an operator can reconcile unfinished delivery.

Rollback must not resubmit provider work or re-deliver an existing selected
artifact.

## Repository and Release Governance

- Hermes changes use a topic branch and are integrated to the user's `origin`
  through the normal local release process.
- Media-bridge changes remain in the separate
  `EndeavorYen/subscription-media-bridge` repository.
- No ToonFlow source repository branch, commit, pull request, or publish action
  is part of this design.
- Runtime deployment adapters and local service configuration are kept separate
  from private run evidence.
- Only sanitized schemas and fixtures may enter version control.

## Resolved Decisions

- Quality profile: quality-first.
- Candidate budget: at most two successful Grok video candidate artifacts per
  shot, with no automatic third candidate or hidden repair wave.
- Canonical validation length: five six-second shots, approximately 30 seconds.
- Image provider: unchanged existing bridge route; primary and fallback policy
  are outside this continuity change.
- Text and shot planning: ToonFlow-controlled Codex route, not Hermes-authored
  shot prompts.
- Video provider: Grok through the existing bridge path.
- Web Imagine fallback: excluded.
- Hermes role: submit, track, and deliver only.
- ToonFlow role: plan, structure continuity, select, assemble, and own state.
- Integration strategy: adapters and versioned contracts; no ToonFlow source
  repository changes.

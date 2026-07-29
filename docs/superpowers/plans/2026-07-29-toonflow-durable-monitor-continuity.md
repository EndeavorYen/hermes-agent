# ToonFlow Durable Monitor and Continuity v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Hermes-triggered ToonFlow story films remain honestly tracked until delivery and generate a coherent five-shot film using ToonFlow-owned Codex planning, direct ordered Grok references, two candidates per shot, and actual selected terminal-frame carryover.

**Architecture:** Hermes adds a plugin-owned SQLite tracker and gateway-bound monitor that polls Control Contract 1.0 and performs idempotent native delivery without adding Hermes core workflow logic. The subscription media bridge preserves typed ordered references and invokes Grok Build's native `reference_to_video` path directly. ToonFlow's existing local integration worktree owns structured planning, sequential shot generation, candidate QC, terminal-frame extraction, selection, and assembly; that worktree is deployed locally but never committed or pushed to the ToonFlow fork.

**Tech Stack:** Python 3.12, SQLite, pytest, Hermes plugin hooks, TypeScript, Node test runner, Knex, FFmpeg/FFprobe, AI SDK structured text/vision, FastAPI, Pydantic v2, Grok Build native video tools.

## Global Constraints

- Hermes may submit, track, report, and deliver only; it must not author shot prompts, call media providers, rank creative candidates, or assemble video.
- ToonFlow is the creative and production source of truth and uses its configured Codex text route for planning and continuity QC.
- Grok Build is the only video provider; no provider fallback and no Web Imagine fallback are allowed.
- The configured image route is unchanged by this work.
- Each story film is five six-second shots with one primary action per shot.
- Each shot may produce at most two successful Grok candidate artifacts; there is no automatic third candidate.
- Shot N+1 must use shot N's selected actual terminal frame.
- Reference order is `identity_anchor`, `previous_terminal_frame` when present, then `scene_camera_anchor`; no collage or candidate grid is accepted.
- Generated media, provider transcripts, private prompts, Slack identifiers, and delivery receipts stay in local runtime state.
- Hermes and media bridge changes use topic branches and may be committed locally; no push occurs without a separate explicit user request.
- The ToonFlow fork worktree remains uncommitted and unpushed. Only its local runtime build may be updated after automated verification.
- Live ToonFlow generation and Slack delivery run only after focused tests, wider tests, diff review, and runtime smoke pass.

---

### Task 1: Add a durable Hermes run-tracking store

**Files:**
- Create: `plugins/toonflow_control/tracking.py`
- Create: `tests/plugins/toonflow_control/test_tracking.py`

**Interfaces:**
- Consumes: run objects returned by `ToonflowControlClient.get_run`.
- Produces: `TrackingRecord`, `TrackingState`, `RunTrackerStore.enroll`, `RunTrackerStore.list_active`, `RunTrackerStore.reconcile`, `RunTrackerStore.reserve_delivery`, and `RunTrackerStore.confirm_delivery`.
- Persists under `~/.hermes/runtime/toonflow-control/tracking.sqlite3` unless a test path is injected.

- [ ] **Step 1: Write failing persistence and idempotency tests**

```python
def test_store_recovers_active_run_after_reopen(tmp_path):
    path = tmp_path / "tracking.sqlite3"
    first = RunTrackerStore(path)
    first.enroll(
        TrackingRecord.new(
            run_id="run-1",
            project_id=42,
            session_id="session-1",
            platform="slack",
            chat_id="C123",
            thread_id="171.22",
        )
    )
    first.close()

    recovered = RunTrackerStore(path).list_active()
    assert [record.run_id for record in recovered] == ["run-1"]


def test_delivery_reservation_is_idempotent_for_selected_checksum(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1"))

    assert store.reserve_delivery("run-1", "a" * 64) is True
    assert store.reserve_delivery("run-1", "a" * 64) is False
    store.confirm_delivery("run-1", "receipt-1")
    assert store.get("run-1").delivery_state is DeliveryState.DELIVERED
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
pytest -q tests/plugins/toonflow_control/test_tracking.py
```

Expected: collection fails because `plugins.toonflow_control.tracking` does not exist.

- [ ] **Step 3: Implement the closed state model and SQLite transitions**

```python
class TrackingState(StrEnum):
    ACCEPTED = "accepted"
    RUNNING = "running"
    DELAYED = "delayed"
    COMPLETED = "completed"
    DELIVERY_PENDING = "delivery_pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class TrackingRecord:
    run_id: str
    project_id: int
    session_id: str
    platform: str
    chat_id: str
    thread_id: str
    state: TrackingState
    last_stage: str
    selected_sha256: str | None
    selected_path: str | None
    delivery_state: DeliveryState
    delivery_receipt: str | None
    created_at: float
    updated_at: float
    last_user_update_at: float | None
```

Use `BEGIN IMMEDIATE` for delivery reservation. Store only one row per `run_id`; update state monotonically except that `delayed` may return to `running` when current activity is observed.

- [ ] **Step 4: Run the focused tests and verify GREEN**

Run:

```bash
pytest -q tests/plugins/toonflow_control/test_tracking.py
```

Expected: all tracking tests pass.

- [ ] **Step 5: Commit the durable store slice**

```bash
git add plugins/toonflow_control/tracking.py tests/plugins/toonflow_control/test_tracking.py
git commit -m "feat: persist ToonFlow run tracking"
```

### Task 2: Bind gateway origins and run an independent Hermes monitor

**Files:**
- Create: `plugins/toonflow_control/monitor.py`
- Create: `plugins/toonflow_control/gateway_delivery.py`
- Modify: `plugins/toonflow_control/__init__.py`
- Modify: `plugins/toonflow_control/tools.py`
- Modify: `plugins/toonflow_control/README.md`
- Create: `tests/plugins/toonflow_control/test_monitor.py`
- Modify: `tests/plugins/toonflow_control/test_plugin.py`
- Modify: `tests/plugins/toonflow_control/test_tools.py`

**Interfaces:**
- Consumes: `RunTrackerStore`, `ToonflowControlClient.get_run`, `pre_gateway_dispatch`, `pre_llm_call`, and the platform adapter's public `send`/`send_video` methods.
- Produces: `GatewayDeliveryRegistry.capture`, `GatewayDeliveryRegistry.bind_session`, `GatewayDeliveryRegistry.send_update`, `GatewayDeliveryRegistry.send_video`, and `ToonflowRunMonitor.run`.
- Adds `film` to the sanitized `toonflow_run_status` result without exposing bridge tokens or provider fields.

- [ ] **Step 1: Write failing monitor lifecycle tests**

```python
@pytest.mark.asyncio
async def test_monitor_recovers_completed_run_and_delivers_once(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1"))
    client = ScriptedClient(
        [{
            "run_id": "run-1",
            "project_id": 42,
            "state": "succeeded",
            "updated_at": 30,
            "film": {
                "output_path": str(tmp_path / "selected-film.mp4"),
                "sha256": "a" * 64,
                "duration_seconds": 30,
            },
        }]
    )
    delivery = RecordingDelivery()
    monitor = ToonflowRunMonitor(store, client, delivery, poll_seconds=0)

    await monitor.reconcile_once()
    await monitor.reconcile_once()

    assert delivery.videos == [("run-1", "a" * 64)]
    assert store.get("run-1").delivery_state is DeliveryState.DELIVERED


@pytest.mark.asyncio
async def test_monitor_marks_silent_run_delayed_without_calling_it_failed(tmp_path):
    store = RunTrackerStore(tmp_path / "tracking.sqlite3")
    store.enroll(record("run-1", updated_at=1))
    monitor = ToonflowRunMonitor(
        store,
        ScriptedClient([processing_run(updated_at=1)]),
        RecordingDelivery(),
        clock=lambda: 601,
        delayed_after_seconds=300,
    )

    await monitor.reconcile_once()

    assert store.get("run-1").state is TrackingState.DELAYED
```

Add a plugin test proving an explicit Slack ToonFlow request captures an opaque origin, binds it to the later Hermes `session_id`, starts one supervised monitor per gateway, and enrolls the successful `toonflow_run` response.

- [ ] **Step 2: Run focused monitor/plugin tests and verify RED**

Run:

```bash
pytest -q tests/plugins/toonflow_control/test_monitor.py tests/plugins/toonflow_control/test_plugin.py tests/plugins/toonflow_control/test_tools.py
```

Expected: failures identify the missing monitor, origin registry, and public `film` field.

- [ ] **Step 3: Implement origin binding, milestone classification, and native delivery**

```python
class ToonflowRunMonitor:
    async def reconcile_once(self) -> None:
        for record in self.store.list_active():
            run = self.client.get_run(record.run_id)
            observation = classify_run(record, run, now=self.clock())
            self.store.reconcile(observation)
            if observation.should_update:
                await self.delivery.send_update(observation)
            if observation.selected_path and observation.selected_sha256:
                if self.store.reserve_delivery(
                    record.run_id, observation.selected_sha256
                ):
                    receipt = await self.delivery.send_video(observation)
                    self.store.confirm_delivery(record.run_id, receipt)
```

`GatewayDeliveryRegistry.capture` stores the current gateway loop, adapter, chat ID, thread ID, and a digest of the explicit ToonFlow message. `bind_session` consumes the matching capture during `pre_llm_call`. The successful `toonflow_run` wrapper enrolls the returned run against the bound `session_id`.

Use `gateway._spawn_supervised` only as the host supervision mechanism; all run and delivery state remains plugin-owned. Slack delivery calls `adapter.send_video` with `thread_id` metadata and stores a sanitized receipt identifier.

- [ ] **Step 4: Run focused monitor/plugin tests and verify GREEN**

Run:

```bash
pytest -q tests/plugins/toonflow_control/test_monitor.py tests/plugins/toonflow_control/test_plugin.py tests/plugins/toonflow_control/test_tools.py
```

Expected: all tests pass and a second reconciliation does not send a duplicate video.

- [ ] **Step 5: Run the complete ToonFlow plugin suite**

Run:

```bash
pytest -q tests/plugins/toonflow_control tests/architecture/test_external_engine_boundaries.py tests/scripts/test_smoke_toonflow_control.py
```

Expected: all tests pass; architecture tests still show no ToonFlow or media-bridge import in Hermes core.

- [ ] **Step 6: Commit the monitor slice**

```bash
git add plugins/toonflow_control tests/plugins/toonflow_control tests/architecture/test_external_engine_boundaries.py
git commit -m "feat: monitor and deliver ToonFlow runs"
```

### Task 3: Preserve typed ordered Grok video references end to end

**Files in `subscription-media-bridge`:**
- Modify: `src/subscription_media_bridge/models.py`
- Modify: `src/subscription_media_bridge/drivers/grok_build_video.py`
- Modify: `integrations/toonflow/subscription-media-bridge.ts`
- Modify: `tests/drivers/test_grok_build_video.py`
- Modify: `tests/integrations/test_toonflow_vendor.py`
- Modify: `tests/integrations/test_toonflow_bridge_e2e.py`

**Files in the local ToonFlow integration worktree:**
- Modify: `src/integrations/mediaBridge/types.ts`
- Modify: `src/integrations/mediaBridge/adapter.ts`
- Modify: `src/integrations/mediaBridge/cutover.ts`
- Modify: `tests/mediaBridge/adapter.test.ts`
- Modify: `tests/mediaBridge/cutover.test.ts`

**Interfaces:**
- Consumes: `MediaJobRequest.references`.
- Produces: optional `ArtifactReference.role` with values `identity_anchor`, `previous_terminal_frame`, and `scene_camera_anchor`.
- A one-image request continues to use `image_to_video`; a two- or three-image story request uses `reference_to_video` directly with target geometry.

- [ ] **Step 1: Write failing bridge tests for direct ordered references**

```python
def test_vendor_submits_three_video_references_without_keyframe_composition(
    run_vendor_harness,
):
    result = run_vendor_harness(video_scenario(3))
    assert len(result["job_requests"]) == 1
    request = result["job_requests"][0]
    assert request["media_type"] == "video"
    assert request["source_artifact"] is None
    assert request["references"] == result["imports"][:3]
    assert request["geometry"] == {"width": 16, "height": 9}
```

```python
@pytest.mark.asyncio
async def test_reference_roles_are_rendered_in_exact_grok_order(driver, request):
    request.references = [
        reference("identity_anchor"),
        reference("previous_terminal_frame"),
        reference("scene_camera_anchor"),
    ]
    await driver.submit(request)
    instruction = recorded_command(driver)
    assert instruction.index("identity_anchor") < instruction.index(
        "previous_terminal_frame"
    ) < instruction.index("scene_camera_anchor")
```

Add ToonFlow adapter tests proving two or three `sourceImages` become `references` with explicit geometry and one source remains `source_artifact`.

- [ ] **Step 2: Run focused bridge tests and verify RED**

Run in `subscription-media-bridge`:

```bash
uv run pytest -q tests/drivers/test_grok_build_video.py tests/integrations/test_toonflow_vendor.py tests/integrations/test_toonflow_bridge_e2e.py
```

Run in the ToonFlow integration worktree:

```bash
npm run test:unit -- tests/mediaBridge/adapter.test.ts tests/mediaBridge/cutover.test.ts
```

Expected: current vendor inserts an image keyframe job and current ToonFlow adapter rejects multiple selected sources.

- [ ] **Step 3: Implement the minimal typed reference contract**

```python
class ReferenceRole(StrEnum):
    IDENTITY_ANCHOR = "identity_anchor"
    PREVIOUS_TERMINAL_FRAME = "previous_terminal_frame"
    SCENE_CAMERA_ANCHOR = "scene_camera_anchor"


class ArtifactReference(RequestModel):
    artifact_id: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    role: ReferenceRole | None = None
```

The Grok instruction renders each role beside its local staged path. The ToonFlow vendor sends imported references directly in one video job instead of creating an intermediate image job. The ToonFlow core adapter maps one selected source to `source_artifact` and two or three ordered selected sources to `references` plus `16:9` geometry.

- [ ] **Step 4: Run focused bridge tests and verify GREEN**

Run the same focused Python and Node commands from Step 2.

Expected: all tests pass; the three-reference request creates exactly one Grok video job.

- [ ] **Step 5: Commit only the media-bridge repository slice**

```bash
git add src/subscription_media_bridge/models.py src/subscription_media_bridge/drivers/grok_build_video.py integrations/toonflow/subscription-media-bridge.ts tests/drivers/test_grok_build_video.py tests/integrations/test_toonflow_vendor.py tests/integrations/test_toonflow_bridge_e2e.py
git commit -m "feat: preserve ordered Grok video references"
```

Do not commit or push the corresponding local ToonFlow worktree changes.

### Task 4: Add ToonFlow-owned structured shot planning and continuity QC

**Files in the local ToonFlow integration worktree:**
- Create: `src/integrations/toonflowControl/filmContinuity.ts`
- Create: `tests/toonflowControl/filmContinuity.test.ts`
- Modify: `src/integrations/toonflowControl/storyFilmProduction.ts`
- Modify: `tests/toonflowControl/storyFilmProduction.test.ts`

**Interfaces:**
- Consumes: the creative brief and ToonFlow's configured `universalAi` Codex text route.
- Produces: `ContinuityShotPlan`, `ContinuityState`, `TransitionIntent`, `ContinuityCandidateEvidence`, `ContinuityDecision`, `planContinuityStory`, and `ContinuityJudge.rank`.
- The planner returns exactly five six-second shots with one primary action and compatible adjacent state.

- [ ] **Step 1: Write failing structured planning and hard-veto tests**

```typescript
test("planner output has five compatible six-second shot contracts", async () => {
  const plans = await planContinuityStory(brief(), async () => validPlannerJson());
  assert.equal(plans.length, 5);
  assert.deepEqual(plans.map((shot) => shot.durationSeconds), [6, 6, 6, 6, 6]);
  assert.equal(plans[1].startState.poseAndPosition, plans[0].endState.poseAndPosition);
});

test("continuity judge vetoes wardrobe and spatial discontinuity", async () => {
  const decision = selectContinuityCandidate([
    evidence(1, { score: 95, hardFailures: ["wardrobe_change"] }),
    evidence(2, { score: 81, hardFailures: [] }),
  ]);
  assert.equal(decision.selectedCandidate, 2);
});

test("continuity judge fails closed when both candidates have hard failures", () => {
  assert.throws(
    () => selectContinuityCandidate([
      evidence(1, { score: 90, hardFailures: ["identity_drift"] }),
      evidence(2, { score: 88, hardFailures: ["teleport"] }),
    ]),
    /continuity_qc_failed/u,
  );
});
```

- [ ] **Step 2: Run focused ToonFlow tests and verify RED**

Run:

```bash
npm run test:unit -- tests/toonflowControl/filmContinuity.test.ts tests/toonflowControl/storyFilmProduction.test.ts
```

Expected: failures identify the missing structured planner and candidate selector.

- [ ] **Step 3: Implement closed Zod state contracts and Codex-backed adapters**

```typescript
export const continuityShotPlanSchema = z.object({
  shotId: z.string().min(1),
  durationSeconds: z.literal(6),
  startState: continuityStateSchema,
  singlePrimaryAction: z.string().min(1),
  endState: continuityStateSchema,
  imagePrompt: z.string().min(1),
  videoPrompt: z.string().min(1),
  transitionIntent: z.enum([
    "continuous",
    "motivated_cut",
    "insert_return",
  ]),
}).strict();
```

`planContinuityStory` invokes `u.Ai.Text("universalAi")` with the brief and strict JSON schema instructions, strips an optional JSON fence, validates exactly five shots, verifies duration, and rejects adjacent incompatible locked fields unless the transition is explicitly motivated.

`ContinuityJudge.rank` sends the previous selected terminal frame, current opening frame, candidate midpoint, and candidate terminal frame to the same ToonFlow-controlled Codex route. It parses only strict JSON and applies hard vetoes before score ranking.

- [ ] **Step 4: Run focused planning/QC tests and verify GREEN**

Run the focused Node command from Step 2.

Expected: all planning and selection tests pass.

- [ ] **Step 5: Keep the ToonFlow changes local**

Run:

```bash
git status --short
```

Expected: the new and modified ToonFlow files remain uncommitted. Do not run `git commit` or `git push` in the ToonFlow repository.

### Task 5: Generate two candidates sequentially and carry the selected terminal frame

**Files in the local ToonFlow integration worktree:**
- Modify: `src/integrations/mediaBridge/client.ts`
- Modify: `src/integrations/mediaBridge/adapter.ts`
- Modify: `src/integrations/toonflowControl/filmProduction.ts`
- Modify: `src/integrations/toonflowControl/storyFilmProduction.ts`
- Modify: `tests/mediaBridge/client.test.ts`
- Modify: `tests/toonflowControl/filmProduction.test.ts`
- Modify: `tests/toonflowControl/storyFilmProduction.test.ts`

**Interfaces:**
- Consumes: `ContinuityShotPlan`, media bridge `/media/v1/source-artifacts`, and the ordered typed reference contract from Task 3.
- Produces: `MediaBridgeClient.importSourceArtifact`, `SubscriptionMediaAdapter.importSourceImage`, `ToonflowFilmProduction.produceSelectedShot`, `ToonflowFilmProduction.assembleSelectedShots`, and `SelectedFilmShot.terminalFrame`.

- [ ] **Step 1: Write failing sequential candidate tests**

```typescript
test("story production selects before generating the next source frame", async () => {
  const events: string[] = [];
  const production = storyProduction({
    generateImage: async (input) => {
      events.push(`image:${input.imageId}:${input.references.map((r) => r.role).join(",")}`);
      return imageResult(input.imageId);
    },
    produceSelectedShot: async (input) => {
      events.push(`video:${input.position}`);
      return selectedShot(input.position);
    },
  });

  await production.produce(storyInput());

  assert.deepEqual(events.slice(0, 5), [
    "image:anchor:",
    "image:shot-1:identity_anchor",
    "video:1",
    "image:shot-2:identity_anchor,previous_terminal_frame",
    "video:2",
  ]);
});

test("film shot creates exactly two candidates and selects one video id", async () => {
  const generated: FilmShotGenerationInput[] = [];
  const selected = await production.produceSelectedShot(
    shotInput({ generateVideo: recordInto(generated), judge: chooseCandidate(2) })
  );
  assert.deepEqual(generated.map((item) => item.candidateIndex), [1, 2]);
  assert.equal(selected.candidateIndex, 2);
  assert.equal(await selectedVideoId(db, selected.videoTrackId), selected.videoId);
});

test("next shot references identity terminal and current scene in that order", async () => {
  const selected = await production.produceSelectedShot(
    shotInput({
      references: [
        reference("identity_anchor"),
        reference("previous_terminal_frame"),
        reference("scene_camera_anchor"),
      ],
    })
  );
  assert.deepEqual(
    selected.generationReferences.map((item) => item.role),
    ["identity_anchor", "previous_terminal_frame", "scene_camera_anchor"],
  );
});
```

- [ ] **Step 2: Run focused sequential tests and verify RED**

Run:

```bash
npm run test:unit -- tests/mediaBridge/client.test.ts tests/toonflowControl/filmProduction.test.ts tests/toonflowControl/storyFilmProduction.test.ts
```

Expected: current film production creates one candidate per shot and all storyboard images before any video.

- [ ] **Step 3: Implement source import, FFmpeg evidence frames, and sequential selection**

```typescript
export interface SelectedFilmShot extends FilmAssemblyShot {
  candidateIndex: 1 | 2;
  terminalFrame: {
    artifactId: string;
    sha256: string;
    filePath: string;
    role: "previous_terminal_frame";
  };
  continuityEvidence: ContinuityDecision;
}
```

For each shot:

1. Persist the current ToonFlow storyboard and track.
2. Generate candidate 1 and candidate 2 with distinct video IDs and idempotency keys.
3. Extract midpoint and terminal PNG frames with FFmpeg.
4. Import the selected terminal PNG through `/media/v1/source-artifacts`.
5. Ask ToonFlow's Codex continuity judge to rank both candidates.
6. Set only the selected candidate as `o_videoTrack.selectVideoId`.
7. Feed the imported selected terminal frame into the next storyboard image request and next Grok reference list.

The default Grok reference list is:

```typescript
[
  { ...identityAnchor, role: "identity_anchor" },
  ...(previousTerminal
    ? [{ ...previousTerminal, role: "previous_terminal_frame" }]
    : []),
  { ...currentSource, role: "scene_camera_anchor" },
]
```

No third candidate is created when both candidates fail; throw `continuity_qc_failed` with the failed dimensions.

- [ ] **Step 4: Run focused sequential tests and verify GREEN**

Run the focused Node command from Step 2.

Expected: all tests pass and event order proves shot N is selected before shot N+1 is generated.

- [ ] **Step 5: Run complete ToonFlow control and media-bridge tests**

Run:

```bash
npm run test:unit -- tests/toonflowControl/*.test.ts tests/mediaBridge/*.test.ts
npm run lint
```

Expected: all tests pass and TypeScript reports no type errors.

- [ ] **Step 6: Keep ToonFlow source uncommitted and unpushed**

Run:

```bash
git status --short
git remote -v
```

Expected: only the known local integration worktree is dirty; no commit or remote mutation is performed.

### Task 6: Prove progress, continuity, assembly, and delivery contracts

**Files:**
- Modify in Hermes: `scripts/smoke_toonflow_control.py`
- Modify in Hermes: `tests/scripts/test_smoke_toonflow_control.py`
- Modify in media bridge: `scripts/live_acceptance.py`
- Modify in media bridge: `tests/scripts/test_live_acceptance.py`
- Modify locally in ToonFlow: `scripts/liveSubscriptionFilmFlow.ts`
- Modify locally in ToonFlow: `tests/toonflowControl/liveFilmFlow.test.ts`

**Interfaces:**
- Consumes: real Control Contract status including `film`, monitor records, per-shot continuity evidence, and selected film.
- Produces: one sanitized proof report containing run ID, five shot IDs, candidate count, selected candidate IDs, boundary results, film checksum, duration, and delivery receipt.

- [ ] **Step 1: Write failing smoke assertions**

```python
def test_smoke_requires_terminal_film_and_tracker_delivery():
    report = smoke_report(
        run=succeeded_run_with_film(),
        tracking=delivered_tracking_record(),
    )
    assert report["shot_count"] == 5
    assert report["duration_seconds"] == 30
    assert report["delivery_state"] == "delivered"
```

Add a ToonFlow live-flow fixture assertion that each shot has exactly two candidate records, one selected record, one terminal-frame artifact, and one passed boundary record.

- [ ] **Step 2: Run focused smoke tests and verify RED**

Run:

```bash
pytest -q tests/scripts/test_smoke_toonflow_control.py
uv run pytest -q tests/scripts/test_live_acceptance.py
npm run test:unit -- tests/toonflowControl/liveFilmFlow.test.ts
```

Expected: reports do not yet require tracker delivery or continuity evidence.

- [ ] **Step 3: Implement sanitized proof collection**

The report contains identifiers and checksums only. It must not contain creative prompts, Slack channel IDs, provider transcript text, authentication state, or generated media bytes.

- [ ] **Step 4: Run complete automated gates**

Run in Hermes:

```bash
pytest -q tests/plugins/toonflow_control tests/architecture/test_external_engine_boundaries.py tests/scripts/test_smoke_toonflow_control.py
```

Run in media bridge:

```bash
uv run pytest -q
uv run ruff check src tests scripts
uv run mypy src
```

Run in ToonFlow:

```bash
npm run test:unit
npm run lint
npm run build
```

Expected: all commands succeed with no test, lint, type, or build failures.

- [ ] **Step 5: Review all three diffs against ownership boundaries**

Run:

```bash
git diff --check
git status --short
```

Review requirements:

- Hermes imports neither ToonFlow internals nor media bridge internals.
- Hermes contains no shot prompts, candidate scoring, FFmpeg assembly, or provider calls.
- Media bridge contains no Slack or Hermes session logic.
- ToonFlow owns planning, state, candidate selection, terminal frames, and assembly.
- No Web Imagine path exists.
- No generated media, provider logs, credentials, or Slack identifiers are staged.

- [ ] **Step 6: Commit the final Hermes and media-bridge proof slices**

Commit in Hermes:

```bash
git add scripts/smoke_toonflow_control.py tests/scripts/test_smoke_toonflow_control.py plugins/toonflow_control/README.md
git commit -m "test: prove durable ToonFlow delivery"
```

Commit in media bridge:

```bash
git add scripts/live_acceptance.py tests/scripts/test_live_acceptance.py
git commit -m "test: prove ToonFlow continuity evidence"
```

Do not commit ToonFlow source changes.

### Task 7: Deploy locally, run runtime recovery smoke, then run the approved live film

**Files:**
- Local runtime only: `/Users/simon/.hermes/runtime/toonflow-subscription-e2e/`
- Local evidence only: `/Users/simon/.hermes/runtime/toonflow-control/`

**Interfaces:**
- Consumes: verified Hermes branch, verified media-bridge branch, locally built ToonFlow integration, configured bridge token, ToonFlow control token, Codex subscription route, Grok Build subscription route, and Slack adapter.
- Produces: a live 30-second selected film and one native Slack delivery receipt.

- [ ] **Step 1: Install the verified vendor adapter and local ToonFlow build**

Use `scripts/install_toonflow_vendor.py` against loopback ToonFlow and media bridge. Build ToonFlow from the local integration worktree and deploy only the built runtime under the existing runtime directory. Do not commit or push the ToonFlow worktree.

- [ ] **Step 2: Run a non-provider runtime recovery smoke**

Submit a fixture run, restart only the Hermes monitor process while the run is non-terminal, and verify:

- the same `run_id` remains active;
- no second ToonFlow run is submitted;
- the tracker returns from `delayed` to `running` when activity changes;
- a terminal fixture delivers once;
- a second reconciliation records no additional upload.

- [ ] **Step 3: Run the approved full ToonFlow live E2E**

Submit one natural outline through Hermes. The resulting run must show:

- ToonFlow-created Codex shot plan;
- five six-second shots;
- two Grok candidates per shot;
- selected terminal frame N referenced by shot N+1;
- five selected videos and one assembled film;
- final duration approximately 30 seconds;
- one current native Slack upload.

- [ ] **Step 4: Perform artifact-level QC**

Create a contact sheet of each selected shot's opening, midpoint, and terminal frame. Score all four boundaries for:

- identity;
- wardrobe;
- pose and position;
- prop state;
- carriage/environment geometry;
- screen direction;
- action handoff;
- aspect ratio and crop.

Reject the live proof if any boundary contains an unexplained teleport, wardrobe change, prop mutation, scene-geometry change, or direction reversal.

- [ ] **Step 5: Record the final evidence and stop conditions**

Report:

- run and project IDs;
- total elapsed time;
- candidate and provider-attempt counts;
- selected candidate per shot;
- failed dimensions and retries;
- four boundary QC results;
- final film path, checksum, dimensions, duration, FPS, and audio;
- Slack delivery receipt;
- remaining quality limitations.

Do not claim success if the provider returned artifacts but the visual QC gate failed.

## Self-Review

- **Spec coverage:** Tasks 1–2 cover persistent tracking, honest delayed state, restart recovery, milestone updates, native Slack delivery, and checksum idempotency. Task 3 covers direct typed 2–3-reference Grok execution. Tasks 4–5 cover ToonFlow-owned Codex planning, structured state, two candidates, hard vetoes, selected terminal-frame carryover, and sequential selection. Tasks 6–7 cover proof, runtime recovery, live E2E, and artifact QC.
- **Placeholder scan:** Every behavior has a named implementation step, test command, expected result, and defined interface; no unfinished marker or unspecified error-handling instruction remains.
- **Type consistency:** `ArtifactReference.role` maps to the same three string values in Python and TypeScript. `SelectedFilmShot.terminalFrame` is the object consumed as the next shot's `previous_terminal_frame`. Hermes consumes only the public Control Contract `film` object and never imports either implementation.
- **Repository boundary:** Hermes and media bridge may receive local commits. ToonFlow source remains an explicitly local, uncommitted runtime integration and is never pushed.

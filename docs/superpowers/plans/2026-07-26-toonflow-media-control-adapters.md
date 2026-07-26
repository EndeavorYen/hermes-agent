# Toonflow Media And Control Adapters Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Toonflow independently generate through the Subscription Media Bridge and expose a versioned supervisory Control API without importing Hermes or provider-specific transports.

**Architecture:** Add a typed loopback Media Contract client and a persistent Toonflow-to-bridge job mapping beneath the existing `u.Ai.Image` and `u.Ai.Video` facade. Add a separately authenticated `/control/v1` router that invokes Toonflow-owned services and state; Hermes remains an optional HTTP client.

**Tech Stack:** Toonflow TypeScript 5.9, Node.js 22, Express 5, Zod 4, Knex/SQLite, built-in `node:test` through `tsx`, Supertest for router tests, existing Toonflow AI and OSS facades.

## Global Constraints

- Base implementation on the reviewed Toonflow commit `bc61ec7`.
- Toonflow must run and complete a fake-bridge generation with Hermes stopped.
- Toonflow owns project, storyboard, image, video, selection, and user-visible task state.
- Toonflow depends only on `/media/v1`; it does not import bridge or Hermes code.
- Bridge URL defaults to `http://127.0.0.1:8765` and may not be supplied by a generation request.
- The bridge credential is a local bearer token named `mediaBridgeToken`, not a provider API key.
- Only logical models `image.standard`, `image.allowed_high_scale`, and `video.subscription` are exposed by the bridge vendor.
- Mutations use deterministic idempotency keys and persist bridge job IDs before polling.
- Control API authentication is separate from Toonflow's UI JWT.
- SeedDance may remain available to users as an unrelated legacy vendor, but it must not be the active/default route for this integration.
- No shared database, ORM model, source import, OAuth token, cookie, or provider response crosses a service boundary.

---

### Task 1: Add A Unit Test Harness And Pinned Media Contract Types

**Files:**
- Modify: `package.json`
- Modify: `yarn.lock`
- Create: `contracts/vendor/media-v1.openapi.yaml`
- Create: `contracts/vendor/media-v1.sha256`
- Create: `src/integrations/mediaBridge/types.ts`
- Create: `src/integrations/mediaBridge/client.ts`
- Create: `src/integrations/mediaBridge/errors.ts`
- Create: `tests/mediaBridge/client.test.ts`

**Interfaces:**
- Consumes: Media Contract 1.0 from the accepted bridge release.
- Produces: `MediaBridgeClient`, `MediaJobRequest`, `MediaJobResponse`,
  `MediaArtifactMetadata`, `MediaBridgeFailure`, and
  `MediaBridgeError`.

- [ ] **Step 1: Add the test command and write failing client tests**

Install the router-test dependency:

```bash
yarn add --dev supertest @types/supertest
```

Add:

```json
{
  "scripts": {
    "test:unit": "node --import tsx --test \"tests/**/*.test.ts\""
  }
}
```

Then create:

```typescript
import assert from "node:assert/strict";
import test from "node:test";
import { MediaBridgeClient } from "../../src/integrations/mediaBridge/client";

test("createJob sends fixed media path, bearer token, and contract version", async () => {
  const calls: Array<{ url: string; init: RequestInit }> = [];
  const client = new MediaBridgeClient({
    baseUrl: "http://127.0.0.1:8765",
    token: "fixture-token",
    fetchImpl: async (url, init) => {
      calls.push({ url: String(url), init: init! });
      return Response.json({ contract_version: "1.0", job_id: "job-1", state: "queued" }, { status: 202 });
    },
  });
  await client.createJob(imageRequest("stable-key"));
  assert.equal(calls[0].url, "http://127.0.0.1:8765/media/v1/jobs");
  assert.equal(new Headers(calls[0].init.headers).get("authorization"), "Bearer fixture-token");
  assert.equal(new Headers(calls[0].init.headers).get("x-contract-version"), "1.0");
});

test("constructor rejects non-loopback URL by default", () => {
  assert.throws(
    () => new MediaBridgeClient({ baseUrl: "https://bridge.example", token: "x" }),
    /loopback/,
  );
});
```

- [ ] **Step 2: Run the test and confirm RED**

Run:

```bash
yarn test:unit
```

Expected: compilation fails because the media bridge client does not exist.

- [ ] **Step 3: Pin the accepted contract**

Copy the accepted `contracts/media-v1.openapi.yaml` from the bridge release,
compute its SHA-256 into `contracts/vendor/media-v1.sha256`, and add a test that
recomputes the checksum. Do not make Toonflow the owner of this schema.

- [ ] **Step 4: Implement strict types and HTTP behavior**

Use these signatures:

```typescript
export interface MediaBridgeClientOptions {
  baseUrl: string;
  token: string;
  fetchImpl?: typeof fetch;
  allowRemote?: boolean;
}

export class MediaBridgeClient {
  constructor(options: MediaBridgeClientOptions);
  capabilities(signal?: AbortSignal): Promise<MediaCapabilities>;
  createJob(request: MediaJobRequest, signal?: AbortSignal): Promise<MediaJobResponse>;
  getJob(jobId: string, signal?: AbortSignal): Promise<MediaJobResponse>;
  cancelJob(jobId: string, signal?: AbortSignal): Promise<MediaJobResponse>;
  getArtifact(artifactId: string, signal?: AbortSignal): Promise<ArrayBuffer>;
}
```

Use `encodeURIComponent` for identifiers, a fixed `/media/v1` prefix, JSON
content type, bearer auth, and `X-Contract-Version: 1.0`. Convert normalized
failure payloads to `MediaBridgeError` without logging the token.

- [ ] **Step 5: Run tests and lint**

Run:

```bash
yarn test:unit
yarn lint
```

Expected: all tests and TypeScript checks pass.

- [ ] **Step 6: Commit Task 1**

```bash
git add package.json contracts/vendor src/integrations/mediaBridge \
  tests/mediaBridge/client.test.ts
git commit -m "feat: add Toonflow media bridge client"
```

---

### Task 2: Add Logical Bridge Models And The AI Facade Adapter

**Files:**
- Create: `data/vendor/subscription-media-bridge.ts`
- Create: `src/integrations/mediaBridge/config.ts`
- Create: `src/integrations/mediaBridge/adapter.ts`
- Modify: `src/utils/ai.ts`
- Modify: `src/lib/fixDB.ts`
- Modify generated vendor catalog through: `scripts/vendor2json.ts`
- Test: `tests/mediaBridge/adapter.test.ts`
- Test: `tests/mediaBridge/vendor.test.ts`

**Interfaces:**
- Consumes: existing `ImageConfig`, `VideoConfig`, `ReferenceList`, task record,
  and model keys with vendor ID `subscription-media-bridge`.
- Produces:
  `isMediaBridgeModel(key: string) -> boolean`,
  `routeProfileFromModel(key: string) -> MediaRouteProfile`, and
  `SubscriptionMediaAdapter.generate(input: BridgeGenerationInput) -> Promise<BridgeGenerationResult>`.

- [ ] **Step 1: Write failing route-mapping tests**

```typescript
test("maps only declared logical model names", () => {
  assert.equal(
    routeProfileFromModel("subscription-media-bridge:image.standard"),
    "image.standard",
  );
  assert.equal(
    routeProfileFromModel("subscription-media-bridge:video.subscription"),
    "video.subscription",
  );
  assert.throws(
    () => routeProfileFromModel("subscription-media-bridge:xai-rest"),
    /unsupported route profile/,
  );
});

test("video adapter rejects a candidate grid source", async () => {
  const adapter = adapterWithFakeClient();
  await assert.rejects(
    adapter.generate(videoInput({ sourceImages: [gridArtifact()] })),
    /one selected source image/,
  );
});
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
yarn test:unit
```

Expected: tests fail because the adapter and logical vendor are absent.

- [ ] **Step 3: Add the logical vendor definition**

Define vendor ID `subscription-media-bridge`, version `1.0`, and inputs:

```typescript
inputs: [
  { key: "baseUrl", label: "本機 Media Bridge 位址", type: "url", required: true },
  { key: "mediaBridgeToken", label: "本機 Bridge Token", type: "password", required: true },
]
```

Expose two image models and one video model:

```typescript
{ name: "Subscription Image Standard", modelName: "image.standard", type: "image", mode: ["text", "singleImage", "multiReference"] }
{ name: "Subscription Image High Scale", modelName: "image.allowed_high_scale", type: "image", mode: ["text", "singleImage", "multiReference"] }
{ name: "Grok Web Imagine Video", modelName: "video.subscription", type: "video", mode: ["singleImage"], audio: false, durationResolutionMap: [{ duration: [6], resolution: ["source"] }] }
```

The vendor template must not contain provider HTTP code. Its media functions
throw a clear error if executed directly because `src/utils/ai.ts` owns this
special adapter path.

- [ ] **Step 4: Implement bridge configuration loading**

Load the vendor row from `o_vendorConfig`, parse only `baseUrl` and
`mediaBridgeToken`, require loopback, and construct `MediaBridgeClient`.
Explicitly ignore `OPENAI_API_KEY` and `XAI_API_KEY`.

- [ ] **Step 5: Route bridge model keys before VM vendor execution**

In `AiImage.run` and `AiVideo.run`, branch before `getVendorTemplateFn`:

```typescript
if (isMediaBridgeModel(modelName)) {
  this.result = await mediaBridgeAdapter().generateBase64({
    modelKey: modelName,
    input,
    taskRecord,
  });
  return this;
}
```

All other vendors retain existing behavior. The adapter converts reference
images to bridge artifacts or bounded request references and returns validated
base64 to the existing `save()` path. It persists the returned bridge artifact
ID and marks ordinary generated frames as `composition_kind=single_image`;
collages and candidate grids remain `composition_kind=collage`.

- [ ] **Step 6: Install the vendor using the existing migration pattern**

Extend `src/lib/fixDB.ts` so a missing `subscription-media-bridge` vendor is
inserted without modifying existing user vendor configuration. Regenerate
`src/lib/vendor.json` with:

```bash
yarn vendor2json
```

- [ ] **Step 7: Run focused and existing checks**

Run:

```bash
yarn test:unit
yarn lint
yarn build
```

Expected: logical bridge model tests pass and existing vendors still compile.

- [ ] **Step 8: Commit Task 2**

```bash
git add data/vendor/subscription-media-bridge.ts src/integrations/mediaBridge \
  src/utils/ai.ts src/lib/fixDB.ts src/lib/vendor.json \
  tests/mediaBridge/adapter.test.ts tests/mediaBridge/vendor.test.ts
git commit -m "feat: route Toonflow media through local bridge"
```

---

### Task 3: Persist Bridge Jobs And Recover Polling

**Files:**
- Modify: `src/lib/initDB.ts`
- Modify: `src/lib/fixDB.ts`
- Create: `src/integrations/mediaBridge/repository.ts`
- Create: `src/integrations/mediaBridge/reconciler.ts`
- Modify: `src/integrations/mediaBridge/adapter.ts`
- Test: `tests/mediaBridge/repository.test.ts`
- Test: `tests/mediaBridge/reconciler.test.ts`

**Interfaces:**
- Consumes: `MediaJobRequest`, Toonflow owner type/ID, and bridge job responses.
- Produces:
  `MediaBridgeJobRepository.createOrGet`,
  `attachBridgeJob`,
  `markTerminal`,
  `listRecoverable`, and
  `reconcileMediaBridgeJobs(deps) -> Promise<ReconcileSummary>`.

- [ ] **Step 1: Write failing persistence tests**

```typescript
test("persists bridge job id before polling", async () => {
  const repository = await testRepository();
  const client = clientReturningJob("bridge-job-1");
  const adapter = testAdapter({ repository, client });
  await adapter.submit(imageBridgeInput({ ownerType: "image", ownerId: 22 }));
  const row = await repository.findByOwner("image", 22);
  assert.equal(row?.bridgeJobId, "bridge-job-1");
  assert.equal(row?.state, "queued");
});

test("reconciler resumes a processing job without resubmitting", async () => {
  const { repository, row } = await storedProcessingJob();
  const client = recordingClientWithTerminalArtifact();
  await reconcileMediaBridgeJobs({ repository, client, oss: fakeOss() });
  assert.equal(client.createJobCalls.length, 0);
  assert.deepEqual(client.getJobCalls, [row.bridgeJobId]);
});
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
yarn test:unit
```

Expected: tests fail because no job repository exists.

- [ ] **Step 3: Add the Toonflow-owned mapping table**

Create `o_mediaBridgeJobs` with:

```text
id
idempotencyKey UNIQUE
requestHash
bridgeJobId
ownerType
ownerId
routeProfile
state
artifactId
failureClass
failureMessage
createdAt
updatedAt
```

This table maps Toonflow state to bridge execution state; it does not duplicate
provider credentials, attempts, or raw responses.

- [ ] **Step 4: Implement deterministic idempotency**

Build keys as:

```typescript
sha256(`toonflow-media-v1\0${ownerType}\0${ownerId}\0${routeProfile}\0${requestHash}`)
```

Create the local mapping first, submit once, and persist `bridgeJobId` before
polling. A duplicate request reuses the same mapping and bridge job.

- [ ] **Step 5: Implement startup reconciliation**

Reconcile `queued`, `preparing`, `submitted`, and `processing` rows. Poll the
existing bridge job, import only a succeeded current artifact, and update the
owning `o_image` or `o_video` row. Map bridge failures to the existing
user-visible `生成失败` state plus a concise recovery message.

- [ ] **Step 6: Wire reconciliation into startup**

Call reconciliation after database initialization and before accepting new
generation work. A bridge outage logs a retryable setup state but does not stop
Toonflow from starting.

- [ ] **Step 7: Run restart tests and build**

Run:

```bash
yarn test:unit
yarn lint
yarn build
```

Expected: tests prove no duplicate submission after a simulated process restart.

- [ ] **Step 8: Commit Task 3**

```bash
git add src/lib/initDB.ts src/lib/fixDB.ts \
  src/integrations/mediaBridge tests/mediaBridge
git commit -m "feat: recover Toonflow bridge jobs"
```

---

### Task 4: Expose The Toonflow Control Contract

**Files:**
- Create: `contracts/control-v1.openapi.yaml`
- Create: `src/integrations/toonflowControl/auth.ts`
- Create: `src/integrations/toonflowControl/types.ts`
- Create: `src/integrations/toonflowControl/service.ts`
- Create: `src/integrations/toonflowControl/router.ts`
- Modify: `src/app.ts`
- Test: `tests/toonflowControl/router.test.ts`
- Test: `tests/toonflowControl/service.test.ts`

**Interfaces:**
- Consumes: Toonflow database/services and `TOONFLOW_CONTROL_TOKEN`.
- Produces:
  `buildControlRouter(deps) -> Router`,
  `ToonflowControlService.createProject`,
  `createRun`,
  `getRun`,
  `cancelRun`, and
  `selectArtifact`.

- [ ] **Step 1: Write failing control authentication tests**

```typescript
test("control API uses its own token", async () => {
  const app = controlTestApp({ token: "control-token" });
  assert.equal((await request(app).get("/control/v1/capabilities")).status, 401);
  assert.equal(
    (await request(app)
      .get("/control/v1/capabilities")
      .set("Authorization", "Bearer control-token")).status,
    200,
  );
});

test("UI JWT is not accepted as a control token", async () => {
  const app = controlTestApp({ token: "control-token" });
  const response = await request(app)
    .get("/control/v1/capabilities")
    .set("Authorization", `Bearer ${validUiJwt()}`);
  assert.equal(response.status, 401);
});
```

- [ ] **Step 2: Write failing idempotent run tests**

```typescript
test("same control idempotency key returns the same run", async () => {
  const service = await controlServiceFixture();
  const request = generateShotsRequest({ idempotencyKey: "hermes-key" });
  const first = await service.createRun(request);
  const second = await service.createRun(request);
  assert.equal(second.runId, first.runId);
});
```

- [ ] **Step 3: Run tests and confirm RED**

Run:

```bash
yarn test:unit
```

Expected: tests fail because the control router is absent.

- [ ] **Step 4: Implement the authoritative Control OpenAPI schema**

Define the six approved endpoints under `/control/v1`, contract version 1.0,
capabilities, project creation, run lifecycle, cancellation, selection, and
stable failure payloads. Route profiles are logical enums only.

- [ ] **Step 5: Implement control services over Toonflow state**

`createRun` validates the project and requested shot IDs, creates Toonflow-owned
task rows, then delegates generation to the existing AI facade. `getRun`
aggregates Toonflow task/image/video state. `cancelRun` marks Toonflow work
cancelled and calls bridge cancellation through the media adapter. Selection
updates Toonflow's current artifact relation only after hash and ownership
validation.

- [ ] **Step 6: Mount control before the UI JWT middleware**

In `src/app.ts`, mount:

```typescript
app.use("/control/v1", buildControlRouter(controlDependencies()));
```

The router applies its own constant-time bearer check. Do not add `/control/v1`
to the UI JWT whitelist.

- [ ] **Step 7: Run control tests and full build**

Run:

```bash
yarn test:unit
yarn lint
yarn build
```

Expected: capabilities, create, poll, cancel, selection, auth separation, and
idempotency tests pass.

- [ ] **Step 8: Commit Task 4**

```bash
git add contracts/control-v1.openapi.yaml src/integrations/toonflowControl \
  src/app.ts tests/toonflowControl
git commit -m "feat: expose Toonflow control contract"
```

---

### Task 5: Cut The Active Integration Over From SeedDance

**Files:**
- Modify: `src/lib/fixDB.ts`
- Modify: `src/routes/project/addProject.ts`
- Modify: `src/routes/project/editProject.ts`
- Modify: `src/routes/production/workbench/generateVideo.ts`
- Modify: `src/routes/production/workbench/batchGenerateVideo.ts`
- Create: `tests/mediaBridge/cutover.test.ts`
- Create: `scripts/smokeMediaBridge.ts`
- Modify: `README.md`

**Interfaces:**
- Consumes: a running fake Media Bridge and the logical bridge vendor.
- Produces: new-project defaults using `image.standard` and
  `video.subscription`, plus a standalone smoke command.

- [ ] **Step 1: Write failing default and image-first tests**

```typescript
test("new integration project defaults to subscription routes", async () => {
  const project = await createProjectWithoutExplicitMediaModels();
  assert.equal(project.imageModel, "subscription-media-bridge:image.standard");
  assert.equal(project.videoModel, "subscription-media-bridge:video.subscription");
});

test("subscription video requires exactly one selected source image", async () => {
  await assert.rejects(
    generateSubscriptionVideo({ uploadData: [] }),
    /one selected source image/,
  );
  await assert.rejects(
    generateSubscriptionVideo({ uploadData: [storyboard(1), storyboard(2)] }),
    /one selected source image/,
  );
});
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
yarn test:unit
```

Expected: current defaults or route validation do not satisfy the assertions.

- [ ] **Step 3: Apply subscription defaults without rewriting legacy projects**

Use the bridge models for newly created integration projects when media models
are absent. Preserve explicit user selections and existing project rows.
SeedDance vendor definitions remain untouched unless a later separate cleanup
is approved.

- [ ] **Step 4: Enforce image-first video at both single and batch routes**

For `video.subscription`, require exactly one resolved image reference per
track, hash the source, and include that hash in the bridge request. Other
legacy video vendors retain their existing supported modes.

- [ ] **Step 5: Add the standalone fake-bridge smoke**

`scripts/smokeMediaBridge.ts` must:

1. create a temporary Toonflow project;
2. submit one fake bridge image;
3. select that image as the single video source;
4. submit one fake bridge video;
5. poll Toonflow-owned states;
6. assert the bridge job mapping and selected artifacts;
7. clean only its temporary test records and files.

- [ ] **Step 6: Run the Toonflow standalone gate**

Run with Hermes stopped:

```bash
yarn test:unit
yarn lint
yarn build
MEDIA_BRIDGE_FAKE_DRIVER=1 yarn tsx scripts/smokeMediaBridge.ts
git diff --check
```

Expected: all checks pass; the smoke reports logical route profiles and no
SeedDance or provider API request.

- [ ] **Step 7: Commit Task 5**

```bash
git add src/lib/fixDB.ts src/routes/project \
  src/routes/production/workbench tests/mediaBridge/cutover.test.ts \
  scripts/smokeMediaBridge.ts README.md
git commit -m "feat: default Toonflow to subscription media"
```

## Plan Acceptance

The plan is complete when Toonflow can start without Hermes, authenticate to a
loopback fake bridge, recover an interrupted job without duplicate submission,
serve `/control/v1` with separate auth, generate image-first video from one
selected image, and default new integration projects away from SeedDance.

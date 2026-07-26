# Grok Web Imagine Video And Live Acceptance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a fail-closed Grok Web Imagine image-first video driver to the Subscription Media Bridge and prove the complete subscription-only Toonflow workflow with bounded live acceptance.

**Architecture:** Wrap the pinned `chrome-cdp-ex` command surface behind a bridge-owned browser controller, then implement readiness, submission, current-result association, and artifact collection as separate state-machine stages. Live tests are opt-in and produce sanitized evidence that proves billing class and route selection without exposing cookies, OAuth tokens, raw prompts, or provider responses.

**Tech Stack:** Subscription Media Bridge Python 3.12, `chrome-cdp-ex` v2.13.1 command surface, local debug Chrome/CDP, FastAPI job executor, pytest fixtures, Toonflow TypeScript smoke harness.

## Global Constraints

- Implement only after the bridge core, Toonflow adapter, and fake workflow plans pass.
- `video.subscription` has one driver: `grok-web-imagine`.
- The driver uses a logged-in Grok browser session and never calls an xAI REST endpoint.
- Every video request contains exactly one selected source image and its SHA-256.
- Source geometry is authoritative; do not hard-code a conflicting aspect ratio.
- `doctor -> list/target -> perceive -> upload/fill/click -> perceive --since-action -> report` is the browser proof sequence.
- The prompt must be observed in the current ProseMirror composer and the submit control must be enabled before clicking.
- Success requires a new current-submission-associated Imagine post, history entry, or result-gallery item.
- Grok's `Explore` result label is acceptable when current-run association is proven.
- Stale screenshots, unassociated `data:image` values, and pre-existing result URLs are invalid.
- No fallback to SeedDance, xAI REST video, or another metered provider is allowed.
- Live generation runs only with `MEDIA_BRIDGE_ALLOW_LIVE_SUBSCRIPTION=1`.
- Generated media and browser traces remain local and uncommitted.

---

### Task 1: Add A Pinned `chrome-cdp-ex` Controller

**Files in `subscription-media-bridge`:**
- Modify: `pyproject.toml`
- Create: `src/subscription_media_bridge/browser/controller.py`
- Create: `src/subscription_media_bridge/browser/models.py`
- Create: `tests/browser/test_controller.py`
- Create: `tests/fixtures/chrome_cdp_ex/action_receipt.json`
- Create: `tests/fixtures/chrome_cdp_ex/perceive.json`

**Interfaces:**
- Consumes: `NODE_BINARY`, `CHROME_CDP_EX_ENTRYPOINT`, and optional
  `CHROME_CDP_PORT`.
- Produces:
  `ChromeCdpExController.run(command: BrowserCommand) -> BrowserResult`,
  `doctor()`, `list_tabs()`, `target(url_pattern)`, `perceive(target)`,
  `upload(target, ref, path)`, `fill(target, ref, text)`,
  `click(target, ref)`, `since_action(target)`, and `report(target)`.

- [ ] **Step 1: Write failing command-construction tests**

```python
def test_doctor_uses_pinned_entrypoint_and_json():
    runner = RecordingRunner(stdout=doctor_ready_fixture())
    controller = ChromeCdpExController(
        node_binary=Path("/fixture/node"),
        entrypoint=Path("/fixture/cdp.mjs"),
        runner=runner,
    )
    result = controller.doctor()
    assert result.ready is True
    assert runner.calls[0] == [
        "/fixture/node",
        "/fixture/cdp.mjs",
        "doctor",
        "--format",
        "json",
    ]


def test_actions_require_settled_receipt():
    controller = controller_with_stdout(action_receipt(state="not-confirmed"))
    with pytest.raises(BrowserActionFailure, match="not-confirmed"):
        controller.click("target-1", "@submit")
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/browser/test_controller.py -q
```

Expected: collection fails because the controller is absent.

- [ ] **Step 3: Add explicit browser configuration**

Require a readable pinned `cdp.mjs` entrypoint and executable Node binary.
Version 1 targets the v2.13.1 command contract. Do not search arbitrary npm
packages or download a browser dependency at runtime.

- [ ] **Step 4: Implement safe subprocess calls**

Use `shell=False`, explicit argv, a 30-second diagnostic timeout, 60-second
action timeout, bounded output, and `--format json --compact` on actions.
Propagate `CDP_PORT` only when configured. Redact CDP WebSocket query values and
browser profile paths from stored evidence.

- [ ] **Step 5: Parse action receipts and recovery classes**

Require `receipt.schema == "chrome-cdp-ex.action-receipt.v1"` and a settled,
confirmed action. Map overlay, stale-ref, wrong-frame, navigation, and network
failures to one bounded recovery command, then re-perceive before one retry.

- [ ] **Step 6: Run tests and commit**

Run:

```bash
uv run pytest tests/browser/test_controller.py -q
uv run ruff check src tests
```

Then:

```bash
git add pyproject.toml src/subscription_media_bridge/browser \
  tests/browser tests/fixtures/chrome_cdp_ex
git commit -m "feat: wrap pinned chrome CDP controller"
```

---

### Task 2: Implement Grok Imagine Readiness And Target Selection

**Files:**
- Create: `src/subscription_media_bridge/drivers/grok_web/readiness.py`
- Create: `src/subscription_media_bridge/drivers/grok_web/page_model.py`
- Create: `tests/drivers/grok_web/test_readiness.py`
- Create: `tests/fixtures/grok_web/imagine_ready.json`
- Create: `tests/fixtures/grok_web/imagine_logged_out.json`

**Interfaces:**
- Consumes: structured doctor, tab list, target, and perception output.
- Produces:
  `GrokWebReadiness.check() -> ReadinessResult` and
  `ImaginePageModel.from_perception(payload)`.

- [ ] **Step 1: Write failing readiness classification tests**

```python
def test_ready_requires_authenticated_imagine_composer():
    readiness = readiness_with_fixture("imagine_ready.json").check()
    assert readiness.ready is True
    assert readiness.target_id == "target-imagine"
    assert readiness.composer_ref == "@composer"
    assert readiness.upload_ref == "@upload"
    assert readiness.submit_ref == "@submit"


def test_logged_out_is_auth_required():
    readiness = readiness_with_fixture("imagine_logged_out.json").check()
    assert readiness.ready is False
    assert readiness.failure_class == FailureClass.AUTH_REQUIRED


def test_generic_x_home_is_capability_unavailable():
    readiness = readiness_with_generic_x_tab().check()
    assert readiness.ready is False
    assert readiness.failure_class == FailureClass.CAPABILITY_UNAVAILABLE
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_readiness.py -q
```

Expected: collection fails because readiness parsing is absent.

- [ ] **Step 3: Implement the readiness sequence**

Run `doctor`, select an existing authenticated Grok/Imagine target by URL and
title, or return `browser_not_ready`. Perceive with controls and depth 8.
Classify sign-in controls as `auth_required`, quota/subscription gates as
`subscription_quota_exceeded`, and missing Imagine surface as
`capability_unavailable`.

- [ ] **Step 4: Resolve controls semantically**

Choose refs from accessible role, name, editable state, upload accept type, and
enabled state. The composer must be a visible contenteditable/ProseMirror
control. The submit ref must be visible and become enabled after fill. Do not
persist refs across a navigation or large DOM rewrite.

- [ ] **Step 5: Run tests and commit**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_readiness.py -q
```

Then:

```bash
git add src/subscription_media_bridge/drivers/grok_web \
  tests/drivers/grok_web tests/fixtures/grok_web
git commit -m "feat: detect Grok Imagine browser readiness"
```

---

### Task 3: Submit One Image-First Imagine Video Request

**Files:**
- Create: `src/subscription_media_bridge/drivers/grok_web/submission.py`
- Create: `src/subscription_media_bridge/drivers/grok_web/evidence.py`
- Create: `tests/drivers/grok_web/test_submission.py`
- Create: `tests/fixtures/grok_web/before_submit.json`
- Create: `tests/fixtures/grok_web/after_fill.json`
- Create: `tests/fixtures/grok_web/after_submit.json`

**Interfaces:**
- Consumes: ready page model, one verified local source image, prompt,
  duration, and source geometry.
- Produces:
  `ImagineSubmission.submit(request) -> BrowserSubmissionRef` containing
  target ID, submitted-at time, source hash, prompt hash, pre-submit result IDs,
  and the first post-submit action evidence ID.

- [ ] **Step 1: Write failing source and composer tests**

```python
def test_submission_rejects_zero_or_multiple_sources():
    submitter = fixture_submitter()
    with pytest.raises(DriverFailure, match="exactly one"):
        submitter.submit(video_request(source_artifacts=[]))
    with pytest.raises(DriverFailure, match="exactly one"):
        submitter.submit(video_request(source_artifacts=[image_a(), image_b()]))


def test_submission_verifies_prompt_and_enabled_submit_before_click():
    controller = RecordingController(fixtures=successful_submission_fixtures())
    submission = submitter(controller).submit(video_request())
    assert controller.operations == [
        "perceive",
        "upload",
        "fill",
        "perceive",
        "click",
        "since_action",
        "report",
    ]
    assert submission.source_sha256 == sha256(source_image_bytes())


def test_disabled_submit_is_submit_failed():
    with pytest.raises(DriverFailure) as error:
        submitter(controller_after_fill(submit_enabled=False)).submit(video_request())
    assert error.value.failure_class == FailureClass.SUBMIT_FAILED
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_submission.py -q
```

Expected: collection fails because submission logic is absent.

- [ ] **Step 3: Validate the selected source**

Require a readable image, matching request hash, valid decoded dimensions, and
no grid/collage marker from Toonflow artifact metadata. Derive aspect ratio from
actual width and height. Reject a request geometry that conflicts with the
source.

- [ ] **Step 4: Capture the pre-submit baseline**

Before mutation, record hashes/IDs/URLs of visible Imagine result cards, posts,
history entries, and gallery items. Store only hashes and sanitized identifiers.
This baseline is required for later current-result association.

- [ ] **Step 5: Upload, fill, verify, and submit**

Use `upload <target> <upload-ref> <source-path>`, then
`fill <target> <composer-ref> <prompt>`. Re-perceive and verify the exact prompt
text is present, the source preview is attached, and the submit control is
enabled. Click once, inspect `--since-action`, and record the latest compact
report. Never resubmit after an ambiguous click receipt.

- [ ] **Step 6: Run tests and commit**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_submission.py -q
```

Then:

```bash
git add src/subscription_media_bridge/drivers/grok_web \
  tests/drivers/grok_web tests/fixtures/grok_web
git commit -m "feat: submit image-first Grok video"
```

---

### Task 4: Associate And Collect Only The Current Result

**Files:**
- Create: `src/subscription_media_bridge/drivers/grok_web/results.py`
- Create: `tests/drivers/grok_web/test_results.py`
- Create: `tests/fixtures/grok_web/result_processing.json`
- Create: `tests/fixtures/grok_web/result_current_explore.json`
- Create: `tests/fixtures/grok_web/result_stale.json`
- Create: `tests/fixtures/grok_web/result_invalid_data_url.json`

**Interfaces:**
- Consumes: `BrowserSubmissionRef` and fresh perception/report snapshots.
- Produces:
  `ImagineResultCollector.poll(ref) -> DriverResult` and
  `collect(ref) -> CollectedArtifact`.

- [ ] **Step 1: Write failing association tests**

```python
def test_new_explore_gallery_item_is_accepted_when_associated():
    collector = collector_with_fixture("result_current_explore.json")
    result = collector.poll(submission_ref(preexisting_ids={"old-1"}))
    assert result.state == DriverJobState.SUCCEEDED
    assert result.result_id == "new-2"


def test_preexisting_result_is_rejected_as_stale():
    collector = collector_with_fixture("result_stale.json")
    with pytest.raises(DriverFailure) as error:
        collector.collect(submission_ref(preexisting_ids={"old-1"}))
    assert error.value.failure_class == FailureClass.ARTIFACT_INVALID


def test_unassociated_data_image_is_never_success():
    collector = collector_with_fixture("result_invalid_data_url.json")
    with pytest.raises(DriverFailure, match="unassociated"):
        collector.collect(submission_ref())
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_results.py -q
```

Expected: collection fails because result association is absent.

- [ ] **Step 3: Implement bounded polling**

Poll every 10 seconds for at most 15 minutes. Re-perceive after navigation or
stale refs. Recognize explicit processing, quota, moderation, failed, and
completed states. Timeout maps to `artifact_timeout` and never triggers a
provider fallback.

- [ ] **Step 4: Require current-result evidence**

A result is current only when it is absent from the pre-submit baseline and has
at least one of:

- a new Imagine post URL;
- a new history ID;
- a new result-gallery ID associated with the current submission surface.

`Explore` is a valid gallery label. A screenshot or page-level data URL without
one of these identifiers is invalid.

- [ ] **Step 5: Download and validate the actual video**

Use the current result's native download control or associated media URL through
the authenticated browser, stage into the bridge artifact directory, require an
MP4/WebM MIME signature, run FFprobe, verify non-zero duration and dimensions,
hash the bytes, and ensure geometry does not stretch the source aspect ratio.

- [ ] **Step 6: Run tests and commit**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_results.py -q
```

Then:

```bash
git add src/subscription_media_bridge/drivers/grok_web/results.py \
  tests/drivers/grok_web/test_results.py tests/fixtures/grok_web
git commit -m "feat: collect current Grok Imagine result"
```

---

### Task 5: Register The Video Driver And Prove Fail-Closed Routing

**Files in `subscription-media-bridge`:**
- Create: `src/subscription_media_bridge/drivers/grok_web/driver.py`
- Modify: `src/subscription_media_bridge/routing.py`
- Modify: `src/subscription_media_bridge/config.py`
- Modify: `src/subscription_media_bridge/main.py`
- Create: `tests/drivers/grok_web/test_driver.py`
- Modify: `tests/test_routing.py`

**Interfaces:**
- Consumes: browser readiness, submission, result collector, and bridge job
  executor.
- Produces: `GrokWebImagineVideoDriver` with
  `driver_id="grok-web-imagine"` and subscription billing.

- [ ] **Step 1: Write failing routing tests**

```python
def test_video_subscription_has_exactly_one_driver():
    plan = resolver_with_ready_drivers().plan(video_request())
    assert [step.driver_id for step in plan.steps] == ["grok-web-imagine"]
    assert plan.steps[0].fallback_on == set()


def test_xai_api_key_does_not_create_video_fallback(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "fixture-not-a-secret")
    registry = build_registry(video_settings())
    assert set(registry.for_media_type(MediaType.VIDEO)) == {"grok-web-imagine"}


def test_browser_failure_is_terminal_for_video():
    result = execute_with_failure(
        video_request(),
        driver_failure(FailureClass.BROWSER_NOT_READY),
    )
    assert result.state == JobState.FAILED
    assert result.failure.failure_class == FailureClass.BROWSER_NOT_READY
    assert result.attempts == 1
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/drivers/grok_web/test_driver.py tests/test_routing.py -q
```

Expected: video route tests fail because the driver is not registered.

- [ ] **Step 3: Implement the driver state machine**

`readiness` performs no mutation. `submit` performs the one verified browser
submission. `poll` and `collect` reuse the persisted `BrowserSubmissionRef`.
`cancel` marks the bridge job cancelled and stops polling; it does not guess at
a Grok UI cancellation control unless that control was observed for the current
result.

- [ ] **Step 4: Require explicit live enablement**

Without `MEDIA_BRIDGE_ALLOW_LIVE_SUBSCRIPTION=1`, readiness returns
`capability_unavailable` with user action describing the opt-in. The capability
response still advertises the profile as disabled and
`billing_class=subscription_included`.

- [ ] **Step 5: Run the complete non-live bridge gate**

Run:

```bash
uv run pytest -q
uv run ruff check src tests
uv run mypy src
git diff --check
```

Expected: all fixture-backed video tests pass and no network/browser mutation
occurs.

- [ ] **Step 6: Commit Task 5**

```bash
git add src/subscription_media_bridge tests
git commit -m "feat: enable subscription Grok Web video"
```

---

### Task 6: Run The Explicit Live Subscription Acceptance

**Files in `subscription-media-bridge`:**
- Create: `scripts/live_acceptance.py`
- Create: `tests/scripts/test_live_acceptance.py`
- Create: `docs/live-acceptance.md`

**Files in Toonflow:**
- Modify: `scripts/smokeMediaBridge.ts`
- Create: `docs/subscription-media-bridge.md`

**Files in Hermes:**
- Modify: `scripts/smoke_toonflow_control.py`
- Modify: `plugins/toonflow_control/README.md`

**Interfaces:**
- Consumes: accepted releases of all three systems, explicit live opt-in, local
  subscription sessions, and local bearer tokens.
- Produces: a sanitized `subscription_media_acceptance_v1.json` under local
  runtime evidence.

- [ ] **Step 1: Write failing acceptance-ledger tests**

```python
def test_acceptance_requires_all_eight_proofs():
    result = build_acceptance_result(partial_evidence())
    assert result["accepted"] is False
    assert result["missing"] == [
        "codex_standard_image",
        "grok_fallback_image",
        "grok_high_scale_image",
        "grok_web_video",
        "billing_negative",
        "subscription_unavailable_fail_closed",
        "toonflow_standalone",
        "hermes_supervised",
    ]


def test_acceptance_rejects_metered_or_unknown_billing():
    evidence = complete_evidence()
    evidence["runs"][0]["billing_class"] = "unknown"
    assert build_acceptance_result(evidence)["accepted"] is False
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/scripts/test_live_acceptance.py -q
```

Expected: collection fails because the acceptance builder is absent.

- [ ] **Step 3: Implement the gated acceptance runner**

Require both:

```text
MEDIA_BRIDGE_ALLOW_LIVE_SUBSCRIPTION=1
MEDIA_BRIDGE_ACCEPTANCE_ACK=consume-subscription-quota
```

The runner refuses to start if `OPENAI_API_KEY` or `XAI_API_KEY` would influence
the driver registry. It records route profile, driver ID, billing class,
attempts, normalized failures, artifact hash/geometry/duration, contract
versions, and timestamps.

- [ ] **Step 4: Execute the eight proofs in order**

1. `image.standard` succeeds through Codex OAuth.
2. A controlled eligible availability failure falls back to Grok Build.
3. `image.allowed_high_scale` succeeds through Grok Build.
4. The selected high-quality source image produces one Grok Web Imagine video.
5. A fixture metered driver is blocked before submission.
6. A disabled subscription route fails closed.
7. Toonflow completes a standalone image-first run with Hermes stopped.
8. Hermes supervises a Toonflow run through `/control/v1` only.

Stop immediately if any successful live run reports a billing class other than
`subscription_included`.

- [ ] **Step 5: Verify privacy and current artifacts**

The ledger must not contain prompts, tokens, cookies, CDP URLs, browser profile
paths, raw provider responses, or rejected artifact paths. Verify each output
hash exists locally and the delivered Toonflow artifact matches the current
selected bridge artifact.

- [ ] **Step 6: Run live acceptance only with explicit authorization**

Run:

```bash
MEDIA_BRIDGE_ALLOW_LIVE_SUBSCRIPTION=1 \
MEDIA_BRIDGE_ACCEPTANCE_ACK=consume-subscription-quota \
uv run python scripts/live_acceptance.py \
  --toonflow-url http://127.0.0.1:10588 \
  --bridge-url http://127.0.0.1:8765
```

Expected: `accepted=true`, eight proofs present, every live success reports
`subscription_included`, the video is associated with the current Imagine
submission, and no SeedDance or provider REST endpoint appears in evidence.

- [ ] **Step 7: Run final per-repository gates**

Bridge:

```bash
uv run pytest -q
uv run ruff check src tests
uv run mypy src
```

Toonflow:

```bash
yarn test:unit
yarn lint
yarn build
```

Hermes:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control \
  tests/architecture/test_external_engine_boundaries.py -q
```

Expected: all gates pass independently.

- [ ] **Step 8: Commit acceptance harnesses in each repository**

Bridge:

```bash
git add scripts/live_acceptance.py tests/scripts/test_live_acceptance.py \
  docs/live-acceptance.md
git commit -m "test: gate subscription media acceptance"
```

Toonflow:

```bash
git add scripts/smokeMediaBridge.ts docs/subscription-media-bridge.md
git commit -m "test: verify standalone subscription media"
```

Hermes:

```bash
git add scripts/smoke_toonflow_control.py \
  plugins/toonflow_control/README.md
git commit -m "docs(toonflow): document supervised acceptance"
```

## Plan Acceptance

The plan is complete when fixture tests prove the browser state machine and one
explicitly authorized live run proves a current image-first Grok Web Imagine
video, all eight acceptance proofs pass, every successful route is classified
as subscription-included, and unavailable subscription paths fail without
SeedDance or metered API fallback.

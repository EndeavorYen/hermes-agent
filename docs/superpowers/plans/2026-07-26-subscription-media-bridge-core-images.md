# Subscription Media Bridge Core And Images Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create an independently releasable local Media Bridge that executes fake, Codex OAuth, and Grok Build image jobs through `/media/v1` without enabling a metered provider API.

**Architecture:** Build a new Python service whose FastAPI boundary, SQLite execution ledger, route resolver, billing guard, artifact store, and provider drivers are separately testable. Provider-specific login and wire behavior remain inside drivers; clients see only normalized route profiles, job states, failures, and artifacts.

**Tech Stack:** Python 3.12, FastAPI, Pydantic 2, HTTPX, SQLite via `aiosqlite`, Uvicorn, PyYAML, pytest, pytest-asyncio, pytest-httpx, Ruff, MyPy.

## Global Constraints

- This is a new `subscription-media-bridge` repository, not a Hermes or Toonflow package.
- Bind to `127.0.0.1` by default and require `MEDIA_BRIDGE_TOKEN` on every `/media/v1` route except `/health`.
- Only `billing_class=subscription_included` may reach `Driver.submit`.
- `metered_api` and `unknown` fail with `billing_policy_blocked`.
- Do not import Hermes or Toonflow modules, read their databases, or expose their internal names.
- `image.standard` uses Codex OAuth first and Grok Build only for the approved availability failure classes.
- `image.allowed_high_scale` uses Grok Build and has no automatic provider fallback.
- Content moderation never triggers a silent provider switch.
- Mutating requests require an idempotency key.
- Tokens, cookies, raw provider responses, and raw browser state never enter API responses or the committed test fixtures.

---

### Task 1: Scaffold The Independent Service And Media Contract

**Files:**
- Create in the new repository: `pyproject.toml`
- Create: `src/subscription_media_bridge/__init__.py`
- Create: `src/subscription_media_bridge/config.py`
- Create: `src/subscription_media_bridge/models.py`
- Create: `contracts/media-v1.openapi.yaml`
- Create: `tests/test_contract_models.py`

**Interfaces:**
- Consumes: environment values `MEDIA_BRIDGE_TOKEN`, `MEDIA_BRIDGE_STATE_DIR`, `MEDIA_BRIDGE_HOST`, and `MEDIA_BRIDGE_PORT`.
- Produces: `Settings`, `MediaJobRequest`, `MediaJob`, `MediaFailure`, `Artifact`, `BillingClass`, `JobState`, and the authoritative Media Contract 1.0 schema.

- [ ] **Step 1: Write failing model and contract tests**

```python
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from subscription_media_bridge.models import BillingClass, MediaJobRequest


def test_media_request_requires_route_and_idempotency_key():
    with pytest.raises(ValidationError):
        MediaJobRequest.model_validate({"media_type": "image", "prompt": "harbor"})


def test_billing_class_has_no_api_key_state():
    assert {value.value for value in BillingClass} == {
        "subscription_included",
        "metered_api",
        "unknown",
    }


def test_openapi_exposes_only_media_v1():
    schema = yaml.safe_load(Path("contracts/media-v1.openapi.yaml").read_text())
    assert schema["info"]["version"] == "1.0.0"
    assert set(schema["paths"]) == {
        "/media/v1/health",
        "/media/v1/capabilities",
        "/media/v1/jobs",
        "/media/v1/jobs/{job_id}",
        "/media/v1/jobs/{job_id}/cancel",
        "/media/v1/artifacts/{artifact_id}",
    }
```

- [ ] **Step 2: Run the tests and confirm RED**

Run:

```bash
uv run pytest tests/test_contract_models.py -q
```

Expected: collection fails because `subscription_media_bridge.models` does not
exist.

- [ ] **Step 3: Add the package and exact enums**

```python
class BillingClass(StrEnum):
    SUBSCRIPTION_INCLUDED = "subscription_included"
    METERED_API = "metered_api"
    UNKNOWN = "unknown"


class JobState(StrEnum):
    QUEUED = "queued"
    PREPARING = "preparing"
    SUBMITTED = "submitted"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class MediaType(StrEnum):
    IMAGE = "image"
    VIDEO = "video"
```

`MediaJobRequest` contains `media_type`, `route_profile`, `prompt`, optional
`geometry`, `references`, optional `source_artifact`, `policy`, and
`idempotency_key`. `Artifact` includes
`composition_kind = single_image | collage | unknown` so image-first video can
reject grids. Set `extra="forbid"` on request models. Define all 13 failure
classes from the design as a `FailureClass` enum.

- [ ] **Step 4: Write the complete OpenAPI 1.0 contract**

The schema must define the six endpoints, bearer authentication, required
idempotency, job states, failure object, artifact metadata, capability response,
and `X-Contract-Version: 1.0`. It must not contain provider OAuth fields,
browser cookies, API keys, or dynamically supplied provider URLs.

- [ ] **Step 5: Verify model and schema consistency**

Run:

```bash
uv run pytest tests/test_contract_models.py -q
uv run ruff check src tests
uv run mypy src
```

Expected: all commands pass.

- [ ] **Step 6: Commit Task 1**

```bash
git add pyproject.toml src contracts tests/test_contract_models.py
git commit -m "feat: define media bridge v1 contract"
```

---

### Task 2: Add The SQLite Job Ledger And Idempotency

**Files:**
- Create: `src/subscription_media_bridge/store.py`
- Create: `src/subscription_media_bridge/hashing.py`
- Create: `tests/test_store.py`

**Interfaces:**
- Consumes: `MediaJobRequest`.
- Produces: `request_sha256(request: MediaJobRequest) -> str` and
  `JobStore.create_or_get(request: MediaJobRequest) -> tuple[MediaJob, bool]`,
  `JobStore.get(job_id: str) -> MediaJob | None`,
  `JobStore.transition(job_id: str, expected: set[JobState], next_state: JobState, **fields) -> MediaJob`,
  and `JobStore.request_cancel(job_id: str) -> MediaJob`.

- [ ] **Step 1: Write failing idempotency and transition tests**

```python
@pytest.mark.asyncio
async def test_same_idempotency_key_returns_existing_job(tmp_path):
    store = await JobStore.open(tmp_path / "jobs.sqlite3")
    request = image_request(idempotency_key="same-key")
    first, created = await store.create_or_get(request)
    second, created_again = await store.create_or_get(request)
    assert created is True
    assert created_again is False
    assert second.job_id == first.job_id


@pytest.mark.asyncio
async def test_reused_key_with_different_payload_is_rejected(tmp_path):
    store = await JobStore.open(tmp_path / "jobs.sqlite3")
    await store.create_or_get(image_request(prompt="one", idempotency_key="key"))
    with pytest.raises(IdempotencyConflict):
        await store.create_or_get(image_request(prompt="two", idempotency_key="key"))


@pytest.mark.asyncio
async def test_terminal_job_cannot_return_to_processing(tmp_path):
    store, job = await completed_job(tmp_path)
    with pytest.raises(InvalidTransition):
        await store.transition(job.job_id, {JobState.SUCCEEDED}, JobState.PROCESSING)
```

- [ ] **Step 2: Run the focused test and confirm RED**

Run:

```bash
uv run pytest tests/test_store.py -q
```

Expected: collection fails because `JobStore` is undefined.

- [ ] **Step 3: Implement canonical hashing and schema creation**

Use sorted, compact JSON over `request.model_dump(mode="json")`, excluding no
semantic fields:

```python
def request_sha256(request: MediaJobRequest) -> str:
    payload = json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
```

Create `jobs`, `attempts`, and `artifacts` tables. Make `idempotency_key` unique.
Store normalized failure class and sanitized evidence ID, never raw provider
responses.

- [ ] **Step 4: Implement compare-and-set transitions**

Transactions use `BEGIN IMMEDIATE`. An update must include both `job_id` and the
expected current state in its predicate. Terminal states are immutable except
for adding already-created artifact metadata.

- [ ] **Step 5: Run persistence tests**

Run:

```bash
uv run pytest tests/test_store.py -q
uv run pytest tests/test_contract_models.py tests/test_store.py -q
```

Expected: all tests pass, including close/reopen recovery.

- [ ] **Step 6: Commit Task 2**

```bash
git add src/subscription_media_bridge/store.py \
  src/subscription_media_bridge/hashing.py tests/test_store.py
git commit -m "feat: persist idempotent media jobs"
```

---

### Task 3: Implement Driver Contracts, Billing Guard, And Route Resolution

**Files:**
- Create: `src/subscription_media_bridge/drivers/base.py`
- Create: `src/subscription_media_bridge/drivers/fake.py`
- Create: `src/subscription_media_bridge/billing.py`
- Create: `src/subscription_media_bridge/routing.py`
- Create: `tests/test_billing.py`
- Create: `tests/test_routing.py`

**Interfaces:**
- Consumes: `MediaJobRequest` and registered `MediaDriver` instances.
- Produces: `DriverCapabilities`, `ReadinessResult`, `ProviderJobRef`,
  `DriverResult`, `BillingGuard.require_subscription(driver) -> None`, and
  `RouteResolver.plan(request) -> RoutePlan`.

- [ ] **Step 1: Write failing billing tests**

```python
def test_metered_driver_is_blocked_before_submit():
    driver = RecordingDriver(billing_class=BillingClass.METERED_API)
    with pytest.raises(BillingPolicyBlocked):
        BillingGuard().require_subscription(driver)
    assert driver.submit_calls == []


def test_unknown_driver_is_blocked_before_submit():
    driver = RecordingDriver(billing_class=BillingClass.UNKNOWN)
    with pytest.raises(BillingPolicyBlocked):
        BillingGuard().require_subscription(driver)


def test_api_key_presence_does_not_enable_metered_driver(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-not-a-secret")
    registry = build_registry(settings_for_tests())
    assert "openai-api" not in registry
```

- [ ] **Step 2: Write failing route tests**

```python
def test_standard_image_route_is_codex_then_grok_build():
    plan = resolver_with_ready_drivers().plan(image_request(route="image.standard"))
    assert [step.driver_id for step in plan.steps] == ["codex-oauth", "grok-build"]
    assert plan.steps[0].fallback_on == {
        FailureClass.AUTH_REQUIRED,
        FailureClass.SUBSCRIPTION_QUOTA_EXCEEDED,
        FailureClass.PROVIDER_UNAVAILABLE,
        FailureClass.RATE_LIMITED,
        FailureClass.CAPABILITY_UNAVAILABLE,
    }


def test_moderation_never_enters_fallback_set():
    plan = resolver_with_ready_drivers().plan(image_request(route="image.standard"))
    assert FailureClass.CONTENT_MODERATION not in plan.steps[0].fallback_on


def test_high_scale_route_has_one_grok_step():
    plan = resolver_with_ready_drivers().plan(
        image_request(route="image.allowed_high_scale")
    )
    assert [step.driver_id for step in plan.steps] == ["grok-build"]
```

- [ ] **Step 3: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/test_billing.py tests/test_routing.py -q
```

Expected: collection fails because the driver and route types are absent.

- [ ] **Step 4: Implement the async driver protocol**

```python
class MediaDriver(Protocol):
    driver_id: str
    billing_class: BillingClass

    async def capabilities(self) -> DriverCapabilities: ...
    async def readiness(self) -> ReadinessResult: ...
    async def submit(self, request: MediaJobRequest) -> ProviderJobRef: ...
    async def poll(self, ref: ProviderJobRef) -> DriverResult: ...
    async def collect(self, ref: ProviderJobRef) -> list[CollectedArtifact]: ...
    async def cancel(self, ref: ProviderJobRef) -> None: ...
```

The fake driver writes a deterministic 1x1 PNG fixture and supports controlled
failure injection only when `MEDIA_BRIDGE_FAKE_DRIVER=1`.

- [ ] **Step 5: Implement route resolution and guard ordering**

The executor must call `BillingGuard.require_subscription` before
`driver.readiness` and before every fallback submission. It may move to the next
step only when the current normalized failure class is in `fallback_on`.

- [ ] **Step 6: Run focused tests**

Run:

```bash
uv run pytest tests/test_billing.py tests/test_routing.py -q
```

Expected: all tests pass and recording drivers show no submission for blocked
billing classes.

- [ ] **Step 7: Commit Task 3**

```bash
git add src/subscription_media_bridge/drivers \
  src/subscription_media_bridge/billing.py \
  src/subscription_media_bridge/routing.py tests/test_billing.py tests/test_routing.py
git commit -m "feat: enforce subscription-only image routing"
```

---

### Task 4: Implement The Codex OAuth Image Driver

**Files:**
- Create: `src/subscription_media_bridge/drivers/codex_oauth.py`
- Create: `src/subscription_media_bridge/sse.py`
- Create: `tests/drivers/test_codex_oauth.py`
- Create: `tests/fixtures/codex_image_events.sse`

**Interfaces:**
- Consumes: ChatGPT-mode credentials from an explicitly configured
  `CODEX_AUTH_FILE`, defaulting to `~/.codex/auth.json`.
- Produces: `CodexOAuthImageDriver` with
  `driver_id="codex-oauth"` and
  `billing_class=BillingClass.SUBSCRIPTION_INCLUDED`.

- [ ] **Step 1: Write failing auth and request tests**

```python
def test_driver_accepts_only_chatgpt_auth_mode(tmp_path):
    path = write_auth(tmp_path, {"auth_mode": "api_key", "tokens": {"access_token": "x"}})
    result = CodexOAuthImageDriver(auth_file=path).readiness_sync()
    assert result.ready is False
    assert result.failure_class == FailureClass.AUTH_REQUIRED


def test_driver_posts_only_to_fixed_codex_responses_endpoint(httpx_mock, tmp_path):
    path = write_chatgpt_auth(tmp_path)
    httpx_mock.add_response(
        method="POST",
        url="https://chatgpt.com/backend-api/codex/responses",
        text=codex_sse_fixture(),
        headers={"content-type": "text/event-stream"},
    )
    artifact = run_collect(CodexOAuthImageDriver(auth_file=path), image_request())
    assert artifact.mime_type == "image/png"
    assert artifact.sha256
```

- [ ] **Step 2: Run the driver tests and confirm RED**

Run:

```bash
uv run pytest tests/drivers/test_codex_oauth.py -q
```

Expected: collection fails because `CodexOAuthImageDriver` is undefined.

- [ ] **Step 3: Implement strict credential loading**

Accept only `auth_mode == "chatgpt"` and a non-empty access token. Ignore
`OPENAI_API_KEY` completely. The endpoint is a module constant:

```python
CODEX_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
```

Do not accept a request-supplied or environment-supplied base URL.

- [ ] **Step 4: Implement the Responses image request and SSE parser**

Send the provider-neutral prompt and references as Responses input content and
use one required `image_generation` tool with bridge-owned aliases for size and
quality. Decode only associated `image_generation_call.result` or
`partial_image_b64` events from the current response.

- [ ] **Step 5: Normalize provider failures**

Map 401/403 to `auth_required`, entitlement/tool absence to
`capability_unavailable`, 429 to `rate_limited` or
`subscription_quota_exceeded` when quota evidence is explicit, 5xx to
`provider_unavailable`, and image-policy refusal to `content_moderation`.
Sanitize response bodies before storing an evidence ID.

- [ ] **Step 6: Run driver and routing tests**

Run:

```bash
uv run pytest tests/drivers/test_codex_oauth.py tests/test_routing.py -q
```

Expected: all tests pass without a network request.

- [ ] **Step 7: Commit Task 4**

```bash
git add src/subscription_media_bridge/drivers/codex_oauth.py \
  src/subscription_media_bridge/sse.py tests/drivers/test_codex_oauth.py \
  tests/fixtures/codex_image_events.sse
git commit -m "feat: add Codex OAuth image driver"
```

---

### Task 5: Implement The Grok Build Image Driver

**Files:**
- Create: `src/subscription_media_bridge/drivers/grok_build.py`
- Create: `src/subscription_media_bridge/process.py`
- Create: `tests/drivers/test_grok_build.py`
- Create: `tests/fixtures/grok_build_success.json`

**Interfaces:**
- Consumes: `GROK_BUILD_BINARY`, defaulting to an executable `grok` on PATH,
  and `GROK_BUILD_AUTH_FILE`, defaulting to `~/.grok/auth.json`.
- Produces: `GrokBuildImageDriver` with
  `driver_id="grok-build"` and subscription billing.

- [ ] **Step 1: Write failing command and artifact tests**

```python
@pytest.mark.asyncio
async def test_driver_uses_native_image_tool_and_disables_other_tools(tmp_path):
    runner = RecordingProcessRunner(stdout=grok_success_fixture(tmp_path))
    driver = ready_grok_driver(tmp_path, runner)
    await driver.submit(image_request(route="image.allowed_high_scale"))
    command = runner.calls[0]
    assert command[0] == str(driver.binary)
    assert "--single" in command
    assert "--disable-web-search" in command
    assert "--no-subagents" in command
    assert "run_terminal_cmd" in command[command.index("--disallowed-tools") + 1]


@pytest.mark.asyncio
async def test_driver_rejects_output_outside_workdir(tmp_path):
    driver = ready_grok_driver(
        tmp_path,
        RecordingProcessRunner(stdout=json_with_image_path("/private/tmp/foreign.png")),
    )
    with pytest.raises(DriverFailure, match="artifact"):
        await run_collect(driver, image_request())
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
uv run pytest tests/drivers/test_grok_build.py -q
```

Expected: collection fails because the Grok driver does not exist.

- [ ] **Step 3: Implement readiness and bounded subprocess execution**

Require both an executable binary and readable Grok auth file. Invoke with
`shell=False`, an explicit work directory, a 300-second default timeout, four
turns maximum, no web search, no subagents, and disallowed filesystem/shell
tools. The instruction permits exactly one native `image_gen` or `image_edit`
tool call.

- [ ] **Step 4: Validate and stage the current generated artifact**

Accept `.png`, `.jpg`, `.jpeg`, or `.webp` only. Resolve the path, require it to
be inside the configured Grok work/session roots, hash the bytes, inspect image
geometry, and copy it into the bridge artifact directory using the artifact ID.

- [ ] **Step 5: Normalize failures and run tests**

Run:

```bash
uv run pytest tests/drivers/test_grok_build.py tests/test_billing.py \
  tests/test_routing.py -q
```

Expected: all tests pass; timeout, missing login, non-zero exit, empty output,
foreign path, and invalid image fixtures return stable failure classes.

- [ ] **Step 6: Commit Task 5**

```bash
git add src/subscription_media_bridge/drivers/grok_build.py \
  src/subscription_media_bridge/process.py tests/drivers/test_grok_build.py \
  tests/fixtures/grok_build_success.json
git commit -m "feat: add Grok Build image driver"
```

---

### Task 6: Expose `/media/v1`, Run Jobs, And Package Artifacts

**Files:**
- Create: `src/subscription_media_bridge/auth.py`
- Create: `src/subscription_media_bridge/executor.py`
- Create: `src/subscription_media_bridge/api.py`
- Create: `src/subscription_media_bridge/main.py`
- Create: `tests/test_api.py`
- Create: `tests/test_executor.py`
- Create: `README.md`

**Interfaces:**
- Consumes: `JobStore`, `RouteResolver`, registered drivers, and bearer token.
- Produces: all six Media Contract endpoints and
  `execute_job(job_id: str) -> None`.

- [ ] **Step 1: Write failing authentication and lifecycle tests**

```python
def test_jobs_require_local_bearer_token(client):
    response = client.post("/media/v1/jobs", json=image_request_dict())
    assert response.status_code == 401


def test_fake_image_job_reaches_succeeded(client, auth_headers):
    created = client.post(
        "/media/v1/jobs",
        headers=auth_headers,
        json=fake_image_request_dict(),
    ).json()
    job = poll_terminal(client, created["job_id"], auth_headers)
    assert job["state"] == "succeeded"
    assert job["billing_class"] == "subscription_included"
    artifact = client.get(
        f"/media/v1/artifacts/{job['artifacts'][0]['artifact_id']}",
        headers=auth_headers,
    )
    assert artifact.status_code == 200
```

- [ ] **Step 2: Run API tests and confirm RED**

Run:

```bash
uv run pytest tests/test_api.py tests/test_executor.py -q
```

Expected: collection fails because the FastAPI application is absent.

- [ ] **Step 3: Implement bearer auth and API routes**

Use `secrets.compare_digest`, reject missing configuration at startup, and set
`Cache-Control: no-store` on job responses. `/health` reports process and schema
health only. `/capabilities` reports route profiles, contract versions, media
limits, readiness state, and billing class without paths or credentials.

- [ ] **Step 4: Implement the background executor**

Create the job transactionally, return `202`, and schedule `execute_job`.
Executor transitions through the declared state machine, records each driver
attempt, applies bounded fallback, validates artifacts, and writes a terminal
state. On startup, resume queued/preparing jobs and reconcile submitted or
processing jobs using their stored provider reference.

- [ ] **Step 5: Add operator instructions and no-spend smoke**

Document:

```bash
export MEDIA_BRIDGE_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
uv run uvicorn subscription_media_bridge.main:app --host 127.0.0.1 --port 8765
curl -H "Authorization: Bearer $MEDIA_BRIDGE_TOKEN" \
  http://127.0.0.1:8765/media/v1/capabilities
```

The default config enables only the fake driver. Real subscription drivers
require explicit configuration.

- [ ] **Step 6: Run the complete non-live gate**

Run:

```bash
uv run pytest -q
uv run ruff check src tests
uv run mypy src
uv run python -m subscription_media_bridge.main --check-config
git diff --check
```

Expected: all tests and static checks pass; `--check-config` reports loopback
binding, contract 1.0, fake-only execution, and no metered driver.

- [ ] **Step 7: Commit Task 6**

```bash
git add src/subscription_media_bridge README.md tests/test_api.py \
  tests/test_executor.py
git commit -m "feat: serve subscription media jobs"
```

## Plan Acceptance

The plan is complete when a fresh checkout can start the bridge, execute a fake
image, recover an interrupted fake job, reject missing auth, reject metered and
unknown billing classes, parse recorded Codex and Grok fixtures, and report
image route capabilities without importing Hermes or Toonflow.

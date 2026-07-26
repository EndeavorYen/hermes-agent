# Hermes Toonflow Control Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a thin Hermes plugin that supervises Toonflow exclusively through the versioned `/control/v1` contract.

**Architecture:** Implement one bundled plugin containing a dependency-free loopback HTTP client, schemas, and small tool handlers. The plugin performs capability negotiation and translates normalized failures, but it never calls the Media Bridge, imports Toonflow code, or owns media workflow state.

**Tech Stack:** Hermes Python 3.11+, standard-library `urllib`, pytest, existing plugin registration API and configuration conventions.

## Global Constraints

- Develop on a topic branch based on `local/main`; never develop on `main`, `local/main`, or `runtime/current`.
- Implement as `plugins/toonflow_control`; do not patch Hermes core.
- The only remote paths this plugin may construct begin with `/control/v1`.
- The plugin must not contain `/media/v1`, provider model IDs, browser selectors, provider API URLs, or OAuth parsing.
- URL defaults to `http://127.0.0.1:10588` and remains loopback-only in version 1.
- `TOONFLOW_CONTROL_TOKEN` is separate from Toonflow's UI JWT and Media Bridge token.
- Hermes monitors Toonflow run IDs, not bridge job IDs.
- Capabilities are fetched before an optional operation or route profile is used.
- No provider spend or browser automation is allowed in the non-live gate.
- Runtime deployment occurs only after the accepted Toonflow Control API is healthy.

---

### Task 1: Build The Strict Toonflow Control Client

**Files:**
- Create: `plugins/toonflow_control/client.py`
- Create: `tests/plugins/toonflow_control/test_client.py`
- Create: `tests/plugins/toonflow_control/__init__.py`

**Interfaces:**
- Consumes: `TOONFLOW_CONTROL_URL`, `TOONFLOW_CONTROL_TOKEN`, and Control
  Contract 1.0 JSON.
- Produces: `ToonflowControlClient`, `ToonflowControlError`,
  `capabilities()`, `create_project(payload)`, `create_run(payload)`,
  `get_run(run_id)`, `cancel_run(run_id)`, and
  `select_artifact(run_id, payload)`.

- [ ] **Step 1: Write failing URL, auth, and path tests**

```python
def test_client_defaults_to_loopback_control_v1():
    client = ToonflowControlClient(token="fixture")
    assert client.base_url == "http://127.0.0.1:10588"


def test_client_rejects_remote_url():
    with pytest.raises(ValueError, match="loopback"):
        ToonflowControlClient(
            base_url="https://toonflow.example",
            token="fixture",
        )


def test_get_run_uses_only_control_contract(http_server):
    client = ToonflowControlClient(
        base_url=http_server.url,
        token="control-token",
        allow_remote_for_tests=True,
    )
    client.get_run("run id/1")
    assert http_server.last_path == "/control/v1/runs/run%20id%2F1"
    assert http_server.last_headers["Authorization"] == "Bearer control-token"
    assert http_server.last_headers["X-Contract-Version"] == "1.0"
```

- [ ] **Step 2: Run the tests and confirm RED**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control/test_client.py -q
```

Expected: collection fails because `plugins.toonflow_control.client` is absent.

- [ ] **Step 3: Implement strict construction**

```python
class ToonflowControlClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        token: str | None = None,
        timeout: float = 30.0,
        allow_remote_for_tests: bool = False,
    ) -> None:
        ...
```

Normalize the origin only, reject embedded credentials/query/fragment, require
loopback unless the explicit test-only flag is true, and require a non-empty
token before making a request.

- [ ] **Step 4: Implement request and error normalization**

Use `urllib.request.Request`, JSON object responses only, URL-quote identifiers,
`Authorization: Bearer`, `Accept: application/json`, and
`X-Contract-Version: 1.0`. Convert non-2xx Control Contract failures to:

```python
class ToonflowControlError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        failure_class: str = "provider_unavailable",
        retryable: bool = False,
        user_action: str = "",
        status_code: int | None = None,
    ) -> None:
        ...
```

Do not return response headers, tokens, or raw response bodies.

- [ ] **Step 5: Run focused tests**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control/test_client.py -q
```

Expected: all URL, path, auth, timeout, non-object response, and normalized error
tests pass.

- [ ] **Step 6: Commit Task 1**

```bash
git add plugins/toonflow_control/client.py tests/plugins/toonflow_control
git commit -m "feat(toonflow): add control contract client"
```

---

### Task 2: Add Capability-Aware Tool Schemas And Handlers

**Files:**
- Create: `plugins/toonflow_control/schemas.py`
- Create: `plugins/toonflow_control/tools.py`
- Create: `tests/plugins/toonflow_control/test_tools.py`

**Interfaces:**
- Consumes: `ToonflowControlClient`.
- Produces tool handlers:
  `toonflow_capabilities`,
  `toonflow_create_project`,
  `toonflow_run`,
  `toonflow_run_status`,
  `toonflow_cancel_run`, and
  `toonflow_select_artifact`.

- [ ] **Step 1: Write failing capability negotiation tests**

```python
def test_run_rejects_unadvertised_route_without_creating_run():
    client = RecordingClient(
        capabilities={
            "contract_version": "1.0",
            "operations": ["generate_shots"],
            "route_profiles": ["image.standard"],
        }
    )
    result = tools.toonflow_run(
        {
            "project_id": "project-1",
            "operation": "generate_shots",
            "route_profile": "image.allowed_high_scale",
            "shot_ids": ["shot-1"],
            "idempotency_key": "request-1",
        },
        client=client,
    )
    assert result["success"] is False
    assert result["failure"]["class"] == "capability_unavailable"
    assert client.create_run_calls == []


def test_status_returns_toonflow_run_without_bridge_fields():
    result = tools.toonflow_run_status(
        {"run_id": "run-1"},
        client=RecordingClient(run={"run_id": "run-1", "state": "processing"}),
    )
    assert result["success"] is True
    assert "bridge_job_id" not in json.dumps(result)
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control/test_tools.py -q
```

Expected: collection fails because schemas and handlers do not exist.

- [ ] **Step 3: Define exact JSON schemas**

Each schema sets `additionalProperties: false`. `toonflow_run` requires:

```json
{
  "project_id": "string",
  "operation": "generate_shots",
  "route_profile": "image.standard",
  "shot_ids": ["string"],
  "candidate_limit": 2,
  "repair_limit": 1,
  "idempotency_key": "string"
}
```

Accept the three logical route profiles only. Do not include a provider, model,
API key, OAuth token, browser session, or bridge URL field.

- [ ] **Step 4: Implement small dependency-injected handlers**

Each handler accepts the tool payload plus an optional client for tests. Return:

```python
{
    "success": True,
    "toonflow": response,
}
```

or:

```python
{
    "success": False,
    "failure": {
        "class": exc.failure_class,
        "retryable": exc.retryable,
        "user_action": exc.user_action,
        "message": str(exc),
    },
}
```

Fetch capabilities before project creation options, run operation, route
profile, cancellation, or selection behavior that is declared optional.

- [ ] **Step 5: Run handler tests**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control/test_tools.py -q
```

Expected: all capability, payload, success, and failure tests pass.

- [ ] **Step 6: Commit Task 2**

```bash
git add plugins/toonflow_control/schemas.py \
  plugins/toonflow_control/tools.py \
  tests/plugins/toonflow_control/test_tools.py
git commit -m "feat(toonflow): add supervisory tools"
```

---

### Task 3: Register The Plugin Without A Core Patch

**Files:**
- Create: `plugins/toonflow_control/__init__.py`
- Create: `plugins/toonflow_control/plugin.yaml`
- Create: `plugins/toonflow_control/README.md`
- Create: `tests/plugins/toonflow_control/test_plugin.py`

**Interfaces:**
- Consumes: Hermes plugin context `ctx`.
- Produces: six tools in toolset `toonflow`, guarded by
  `check_toonflow_configured()`.

- [ ] **Step 1: Write failing registration tests**

```python
def test_register_exposes_only_control_tools():
    ctx = RecordingPluginContext()
    plugin.register(ctx)
    assert [item.name for item in ctx.tools] == [
        "toonflow_capabilities",
        "toonflow_create_project",
        "toonflow_run",
        "toonflow_run_status",
        "toonflow_cancel_run",
        "toonflow_select_artifact",
    ]
    assert {item.toolset for item in ctx.tools} == {"toonflow"}


def test_check_reports_missing_control_token(monkeypatch):
    monkeypatch.delenv("TOONFLOW_CONTROL_TOKEN", raising=False)
    ok, message = plugin.check_toonflow_configured()
    assert ok is False
    assert "TOONFLOW_CONTROL_TOKEN" in message
```

- [ ] **Step 2: Run tests and confirm RED**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control/test_plugin.py -q
```

Expected: import fails because the plugin entry point is absent.

- [ ] **Step 3: Add the manifest**

```yaml
name: toonflow-control
version: 1.0.0
description: Optional supervisory control of Toonflow through /control/v1.
author: local-integration
kind: backend
provides_tools:
  - toonflow_capabilities
  - toonflow_create_project
  - toonflow_run
  - toonflow_run_status
  - toonflow_cancel_run
  - toonflow_select_artifact
```

- [ ] **Step 4: Register tools through the standard plugin API**

```python
def register(ctx) -> None:
    for name, schema, handler in tools.TOOL_DEFINITIONS:
        ctx.register_tool(
            name=name,
            toolset="toonflow",
            schema=schema,
            handler=handler,
            check_fn=check_toonflow_configured,
        )
```

The check verifies only URL shape, token presence, and client construction. It
does not perform generation or block Hermes startup when Toonflow is stopped.

- [ ] **Step 5: Document operator configuration**

Document separate tokens, loopback-only version 1, startup order, capability
check, and failure meanings. Explicitly state that Hermes does not supply media
OAuth or invoke Codex/Grok for Toonflow.

- [ ] **Step 6: Run plugin tests and discovery check**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control -q
PYTHONPATH=. venv/bin/python -m pytest \
  tests/hermes_cli/test_plugin_scanner_recursion.py \
  tests/hermes_cli/test_plugins.py -q
```

Expected: plugin tests pass and normal plugin discovery remains green.

- [ ] **Step 7: Commit Task 3**

```bash
git add plugins/toonflow_control tests/plugins/toonflow_control
git commit -m "feat(toonflow): register control plugin"
```

---

### Task 4: Enforce The Boundary And Run A No-Spend Runtime Smoke

**Files:**
- Modify: `tests/architecture/test_external_engine_boundaries.py`
- Modify: `docs/external-control-and-visual-engines.md`
- Create: `scripts/smoke_toonflow_control.py`
- Create: `tests/scripts/test_smoke_toonflow_control.py`

**Interfaces:**
- Consumes: a Toonflow fake-control fixture or live local `/control/v1`.
- Produces: architecture assertions and a `--no-spend` smoke result.

- [ ] **Step 1: Write failing architecture assertions**

```python
def test_toonflow_plugin_uses_only_control_contract() -> None:
    root = REPO_ROOT / "plugins" / "toonflow_control"
    source = "\n".join(path.read_text() for path in root.rglob("*.py"))
    assert "/control/v1" in source
    assert "/media/v1" not in source
    assert "chatgpt.com/backend-api" not in source
    assert "api.x.ai" not in source


def test_hermes_does_not_import_toonflow_or_media_bridge() -> None:
    assert _production_importers("toonflow") == []
    assert _production_importers("subscription_media_bridge") == []
```

- [ ] **Step 2: Run architecture tests and confirm RED**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/architecture/test_external_engine_boundaries.py -q
```

Expected: the new assertions fail until boundary documentation and plugin code
are aligned.

- [ ] **Step 3: Add a no-spend smoke**

The script accepts `--base-url`, reads `TOONFLOW_CONTROL_TOKEN`, fetches
capabilities, creates one fake-driver run with an explicit idempotency key,
polls the Toonflow run, and asserts no response contains bridge job IDs,
provider model IDs, or billing credentials. `--no-spend` rejects capabilities
that do not advertise the fake route.

- [ ] **Step 4: Update boundary and deployment documentation**

Add Toonflow as a third external control boundary. Deployment order is:

1. Media Bridge fake or accepted release;
2. Toonflow Control API;
3. Hermes plugin;
4. runtime smoke.

Rollback disables or removes the plugin while preserving Toonflow and bridge
state.

- [ ] **Step 5: Run the complete Hermes gate**

Run:

```bash
PYTHONPATH=. venv/bin/python -m pytest \
  tests/plugins/toonflow_control \
  tests/architecture/test_external_engine_boundaries.py \
  tests/scripts/test_smoke_toonflow_control.py -q
PYTHONPATH=. venv/bin/python scripts/smoke_toonflow_control.py \
  --base-url http://127.0.0.1:10588 --no-spend
rtk git diff --check
```

Expected: focused tests and fake-control smoke pass with no provider request.

- [ ] **Step 6: Commit Task 4**

```bash
git add tests/architecture/test_external_engine_boundaries.py \
  docs/external-control-and-visual-engines.md \
  scripts/smoke_toonflow_control.py \
  tests/scripts/test_smoke_toonflow_control.py
git commit -m "test(toonflow): enforce external control boundary"
```

## Plan Acceptance

The plan is complete when the bundled plugin is discoverable, all six tools
operate against a Control Contract fake, architecture tests forbid media and
provider coupling, missing Toonflow configuration degrades cleanly, and a
no-spend runtime smoke supervises one Toonflow fake run.

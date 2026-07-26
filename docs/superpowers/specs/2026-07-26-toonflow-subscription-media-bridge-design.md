# Toonflow Subscription Media Bridge Design

## Status

The architecture in this document is approved at the design-conversation level.
Implementation is intentionally deferred until the written specification has
been reviewed. This change is documentation-only and does not authorize provider
spend, browser automation, deployment, or changes to the Toonflow repository.

## Objective

Integrate Toonflow with Hermes as an optional supervisory control plane while
keeping both projects independently runnable, releasable, and maintainable.
Image and video generation must use the user's existing product subscriptions
instead of separately billed provider APIs:

- standard image generation uses the OpenAI/Codex subscription path first;
- allowed higher-scale image generation uses the xAI/Grok subscription path
  first;
- video generation uses Grok Web Imagine through the user's authenticated
  browser session;
- no route may silently fall back to an API key or usage-billed provider API.

The integration surface is limited to versioned contracts and thin adapters.
Hermes, Toonflow, and the media execution layer must not import each other's
application code or share a database.

## Product Contract

- Toonflow remains a complete standalone product and owns its projects,
  storyboard, UI, database, generation requests, and task state.
- Hermes is an optional upper-level supervisor. It can create or inspect a
  Toonflow run, apply a route profile, cancel work, and select an artifact
  through a thin control adapter.
- A separate `subscription-media-bridge` process owns subscription-authenticated
  media execution and provider-specific automation.
- Toonflow can call the media bridge without Hermes running.
- Hermes does not become a proxy for every media request and does not expose its
  internal Visual Agent tools as a Toonflow dependency.
- Provider/model identifiers remain behind logical route profiles so provider
  changes do not alter the Toonflow workflow contract.
- Subscription usage can still consume plan quotas or credits. The guarantee is
  that the approved routes do not incur a separate provider API bill.
- If an eligible subscription route is unavailable, the request fails closed
  with a structured setup or availability error.

## Architecture

```mermaid
flowchart LR
    U["User"] --> H["Hermes Agent"]
    H --> HA["Thin Toonflow Control Adapter"]
    HA --> CA["Toonflow Control API /control/v1"]
    U --> T["Toonflow UI"]
    CA --> T
    T --> TA["Thin Media Vendor Adapter"]
    TA --> MA["Subscription Media Bridge /media/v1"]
    MA --> O["Codex OAuth Image Driver"]
    MA --> G["Grok Build Image Driver"]
    MA --> W["Grok Web Imagine Video Driver"]
```

There are three independently versioned systems and two contracts:

1. Hermes depends only on the Toonflow Control Contract.
2. Toonflow implements the Control Contract and depends only on the Media
   Contract.
3. Subscription Media Bridge implements the Media Contract and owns all
   provider transports.

The media bridge is a third repository and process. It does not live inside the
Hermes or Toonflow source tree. Each consumer pins a released OpenAPI contract
version and may generate a local client from that schema. No shared runtime
package is required.

### Toonflow Responsibilities

Toonflow is the business-system source of truth. It owns:

- project, character, storyboard, shot, and asset relationships;
- user-visible workflow and approval state;
- requested route profile and generation intent;
- mapping a Toonflow generation row to a media bridge job;
- polling and reconciling bridge job state;
- importing selected artifacts into Toonflow-managed storage;
- user-visible retry, cancellation, and setup-required states.

Toonflow does not know how Codex OAuth, Grok Build authentication, Chrome CDP,
Imagine submission, or provider result extraction works.

### Hermes Responsibilities

Hermes is a control-plane client. Its `toonflow-control` adapter owns:

- translating a natural supervisory request into a Control Contract request;
- reading Toonflow capabilities before using optional features;
- attaching a logical route profile or quality policy;
- monitoring, cancelling, or selecting results through Toonflow;
- reporting structured Toonflow failures without reclassifying them as success.

The adapter must be a plugin or equivalent extension surface. It must not patch
Hermes core, import Toonflow models, access the Toonflow database, or call media
bridge drivers directly.

### Subscription Media Bridge Responsibilities

The bridge is the execution-system source of truth for a media job. It owns:

- route-profile resolution and billing-policy enforcement;
- subscription-session readiness checks;
- provider driver invocation;
- bounded fallback and retry decisions;
- normalized job state and failure classes;
- temporary artifacts, hashes, and execution provenance;
- capability discovery and provider health observations.

The bridge does not own projects, storyboards, shot approval state, or durable
Hermes memory. It may keep a small execution ledger for idempotency, recovery,
and audit, with a configurable retention period.

## Deployment Boundary

Version 1 is a same-host integration:

- Toonflow Control API and the Media Bridge bind to `127.0.0.1` by default.
- Hermes calls Toonflow over loopback HTTP.
- Toonflow calls the bridge over loopback HTTP.
- Each boundary uses a different local bearer token with least privilege.
- Tokens are read from local secret storage or environment injection and are
  never committed, returned in status payloads, or copied between services.

Polling is the only required completion mechanism in version 1. Webhooks are
excluded so that neither service must expose a callback server or share network
lifecycle assumptions. A later remote deployment must define TLS, service
identity, and network authorization as a separate design.

## Control Contract

The Toonflow-owned Control Contract is versioned at `/control/v1`:

- `GET /control/v1/capabilities`
- `POST /control/v1/projects`
- `POST /control/v1/runs`
- `GET /control/v1/runs/{run_id}`
- `POST /control/v1/runs/{run_id}/cancel`
- `POST /control/v1/runs/{run_id}/selection`

The minimum run request is:

```json
{
  "project_id": "project_123",
  "operation": "generate_shots",
  "route_profile": "image.standard",
  "input": {
    "shot_ids": ["shot_01", "shot_02"]
  },
  "quality_policy": {
    "candidate_limit": 2,
    "repair_limit": 1
  },
  "idempotency_key": "hermes-request-uuid"
}
```

The response contains a Toonflow-owned run identifier and never exposes bridge
credentials or provider session data:

```json
{
  "contract_version": "1.0",
  "run_id": "run_456",
  "state": "queued",
  "accepted_route_profile": "image.standard",
  "created_at": "2026-07-26T10:00:00Z"
}
```

Control capabilities advertise supported operations, route profiles, contract
minor versions, limits, and optional selection behavior. Hermes must use
capability negotiation instead of assuming that a newly released Toonflow
feature exists.

## Media Contract

The bridge-owned Media Contract is versioned at `/media/v1`:

- `GET /media/v1/health`
- `GET /media/v1/capabilities`
- `POST /media/v1/jobs`
- `GET /media/v1/jobs/{job_id}`
- `POST /media/v1/jobs/{job_id}/cancel`
- `GET /media/v1/artifacts/{artifact_id}`

The minimum media request is provider-neutral:

```json
{
  "media_type": "image",
  "route_profile": "image.standard",
  "prompt": "A wide establishing shot of a quiet harbor at dawn",
  "geometry": {
    "width": 1536,
    "height": 1024
  },
  "references": [],
  "policy": {
    "content_scale": "standard",
    "candidate_limit": 2,
    "repair_limit": 1
  },
  "idempotency_key": "toonflow-generation-uuid"
}
```

For image-first video, the request refers to one selected source artifact per
shot:

```json
{
  "media_type": "video",
  "route_profile": "video.subscription",
  "prompt": "Slow push-in with subtle water movement",
  "source_artifact": {
    "artifact_id": "artifact_789",
    "sha256": "expected-source-hash"
  },
  "geometry": {
    "width": 1536,
    "height": 1024
  },
  "duration_seconds": 6,
  "idempotency_key": "toonflow-video-uuid"
}
```

Candidate grids or collages are never accepted as a single video source. A
multi-shot project submits one video job per selected shot image and assembles
the returned clips in Toonflow.

Media job states are:

- `queued`
- `preparing`
- `submitted`
- `processing`
- `succeeded`
- `failed`
- `cancelled`

Every successful result includes artifact identifiers, hashes, media geometry,
MIME type, and sanitized provenance. The artifact payload is retrieved
separately so polling remains lightweight.

## Route Profiles

Toonflow and Hermes select logical profiles, not providers:

### `image.standard`

- Primary: OpenAI/Codex subscription-authenticated image capability.
- Fallback: Grok Build subscription-authenticated image capability.
- Fallback is allowed only for authentication availability, subscription quota,
  transient provider failure, rate limit, or an explicit capability mismatch.
- Content moderation is not an availability failure and does not trigger a
  silent provider switch.

### `image.allowed_high_scale`

- Primary: Grok Build subscription-authenticated image capability.
- Fallback: none by default.
- This route is intended for allowed prompts whose composition, scale, or
  provider characteristics are better served by xAI.
- The route name does not weaken content or safety policy.

### `video.subscription`

- Primary: Grok Web Imagine through the user's existing authenticated browser
  session.
- Fallback: none.
- Browser readiness, composer submission, result association, artifact
  extraction, and source-image geometry must all be verified.
- Direct xAI video API requests are prohibited under this profile.

Profile definitions are bridge configuration. Adding or changing a driver must
not require a Toonflow schema migration or a Hermes release while the profile's
declared behavior and capabilities remain compatible.

## Subscription Transport Model

Subscription authentication belongs to the bridge driver, not Hermes:

- The Codex driver uses the locally authenticated ChatGPT/Codex subscription
  capability and never accepts an OpenAI API key.
- The Grok Build image driver uses the local Grok Build login and its native
  image tool, not the xAI REST image endpoint.
- The Grok Web Imagine video driver uses a logged-in browser profile and CDP
  automation to submit, associate, and retrieve the current Imagine result.

Hermes may supervise the request but does not lend an OAuth token to Toonflow.
Toonflow receives neither OAuth tokens nor browser cookies. Authentication
refresh, logout, and setup-required remediation stay inside the driver boundary.

Browser automation is less stable than an API. The Web Imagine driver therefore
implements explicit readiness checks, versioned browser selectors or semantic
locators, current-submission association, bounded polling, and structured
failure evidence. It never converts an unassociated screenshot or stale
`data:image` value into a successful video result.

## Driver Interface

Every bridge driver implements the same internal interface:

```text
capabilities() -> DriverCapabilities
readiness() -> ReadinessResult
submit(NormalizedMediaRequest) -> ProviderJobRef
poll(ProviderJobRef) -> ProviderJobState
collect(ProviderJobRef) -> ArtifactSet
cancel(ProviderJobRef) -> CancelResult
```

Drivers return normalized data and never write Toonflow state. Provider-specific
payloads remain private bridge diagnostics and are not part of the Media
Contract.

Driver capability declarations include supported media types, source-image
support, dimensions, duration bounds, subscription authentication state, and
`billing_class`.

## Billing Guard

The bridge evaluates billing eligibility before submission and again before a
fallback:

```text
billing_class = subscription_included | metered_api | unknown
```

Only `subscription_included` is accepted. `metered_api` and `unknown` fail with
`billing_policy_blocked`. The bridge must reject:

- drivers configured with provider API keys;
- direct OpenAI or xAI usage-billed REST endpoints;
- a fallback whose billing class differs from the approved route;
- an unclassified transport;
- dynamically supplied provider base URLs or credentials from a request.

The billing decision and selected transport are written to sanitized provenance.
An automated test must prove that the presence of an API key cannot silently
activate a metered driver.

## Idempotency And State Reconciliation

Both contracts require an idempotency key on mutations. Repeating the same key
and semantically identical request returns the existing resource. Reusing a key
with a different payload returns `invalid_request`.

Toonflow persists its bridge job identifier before beginning normal polling. On
restart it reconciles non-terminal jobs through `GET /media/v1/jobs/{job_id}`.
The bridge persists enough execution state to avoid duplicate browser
submissions after process restart.

Hermes monitors Toonflow run state rather than media job state. This preserves a
single control-plane authority and prevents Hermes and Toonflow from racing to
cancel, retry, or select the same provider result.

## Failure Contract

All failures contain a stable class, retryability, user action, and sanitized
evidence reference. Version 1 classes are:

- `invalid_request`
- `capability_unavailable`
- `auth_required`
- `subscription_quota_exceeded`
- `provider_unavailable`
- `rate_limited`
- `content_moderation`
- `browser_not_ready`
- `submit_failed`
- `artifact_timeout`
- `artifact_invalid`
- `cancelled`
- `billing_policy_blocked`

Example:

```json
{
  "state": "failed",
  "failure": {
    "class": "auth_required",
    "retryable": false,
    "user_action": "Sign in to Grok in the configured browser profile.",
    "evidence_id": "evidence_local_123"
  }
}
```

Provider health and content policy remain separate. A moderation refusal does
not mark a provider unhealthy, and an authentication failure does not initiate
prompt repair. Automatic retries are bounded by the selected profile and never
cross the billing guard.

## Artifact And Privacy Contract

The bridge records:

- route profile and selected driver;
- provider family and bridge-owned model alias;
- billing class;
- attempt count and normalized failure classes;
- input reference hashes and output artifact hashes;
- source geometry and returned geometry;
- timestamps needed for recovery and audit.

It does not expose tokens, cookies, raw provider responses, or browser storage.
Raw prompts and generated media remain local by default and follow a configured
retention policy. Toonflow imports only current selected artifacts into its own
storage. Hermes receives identifiers, status, and user-relevant summaries, not
rejected candidates or private bridge diagnostics.

## Contract Versioning

- The URL major version changes only for incompatible schema or semantic
  changes.
- Additive fields and capabilities use minor contract versions.
- Unknown response fields must be ignored.
- Unknown enum values must be preserved as `unknown` and handled safely.
- A client declares its supported major and minor version.
- The server capability response declares its supported range.
- An unsupported major version fails before creating a run or media job.
- Deprecation requires at least one released compatibility window and contract
  fixtures for both old and new behavior.

Each contract has one authoritative OpenAPI document in its implementing
repository. Consumers pin a released copy or checksum for generated clients and
contract tests. This avoids a shared source package while still detecting drift.

## Independent Maintenance Rules

| Change | Hermes impact | Toonflow impact | Bridge impact |
| --- | --- | --- | --- |
| Hermes release or internal tool rename | Adapter-only if Control Contract changes | None | None |
| Toonflow UI or database migration | None when Control Contract is stable | Internal | None |
| Provider model rename | None | None | Driver/config only |
| Provider login or browser UI change | None | Structured job failure only | Driver-only repair |
| New subscription image provider | None | Optional new capability/profile | New driver |
| Media Contract major version | None | Media adapter update | Compatibility endpoint |
| Control Contract major version | Control adapter update | Compatibility endpoint | None |

The projects must not share:

- database tables, migrations, or ORM models;
- in-process imports or source-tree path dependencies;
- Hermes internal tool names;
- Toonflow implementation class names;
- provider cookies, OAuth tokens, API keys, or browser profiles;
- release branches or synchronized deployment requirements.

## Verification Strategy

### Contract Tests

- Hermes adapter tests run against a Toonflow Control Contract fake.
- Toonflow control tests run against a Hermes-shaped consumer fixture.
- Toonflow media adapter tests run against a bridge Media Contract fake.
- Bridge provider-independent tests run against normalized request fixtures.
- Pinned OpenAPI checks detect incompatible contract drift before release.

### Bridge Unit Tests

- route-profile selection and bounded fallback;
- billing-class rejection, including API-key presence;
- idempotency and restart recovery;
- failure normalization;
- artifact hash and geometry validation;
- provider payload sanitization;
- no moderation-to-provider-health misclassification.

### Driver Integration Tests

- Codex subscription readiness and one non-spending capability smoke;
- Grok Build subscription readiness and one non-spending capability smoke;
- Grok Web browser/CDP doctor, composer readiness, and result association using
  a deterministic local fixture;
- cancellation and timeout behavior without duplicate submission.

### Live Acceptance

Live generation requires explicit enablement because it consumes subscription
quota. The release gate is:

1. one standard image through Codex subscription;
2. one forced eligible fallback to Grok Build without an API call;
3. one allowed high-scale image through Grok Build;
4. one image-first video through Grok Web Imagine;
5. evidence that each successful job reports
   `billing_class=subscription_included`;
6. a negative test showing that unavailable subscription routes fail closed;
7. a Toonflow standalone run with Hermes stopped;
8. a Hermes-supervised Toonflow run using only the Control Contract.

Successful transport is not sufficient for visual acceptance. Image and video
artifacts must also pass current-artifact association, geometry, validity, and
the applicable Toonflow quality checks.

## Delivery Phases

### Phase 1: Contracts And Fake Bridge

- publish Control and Media OpenAPI version 1 documents;
- implement a deterministic fake media bridge;
- add the Toonflow media adapter and state reconciliation;
- prove Toonflow can complete a fake standalone generation run.

### Phase 2: Subscription Image Drivers

- create the independent bridge repository and execution ledger;
- implement billing guard and route profiles;
- implement Codex OAuth and Grok Build image drivers;
- verify primary/fallback behavior with bounded subscription-enabled smokes.

### Phase 3: Hermes Control Adapter

- add the `toonflow-control` Hermes plugin;
- implement capability negotiation and run lifecycle tools;
- prove Hermes upgrades do not affect Toonflow standalone operation.

### Phase 4: Grok Web Imagine Video

- implement browser readiness, real submission, result association, artifact
  extraction, geometry preservation, and bounded timeout;
- replace Toonflow's SeedDance video adapter with
  `video.subscription`;
- retain no direct SeedDance or xAI REST fallback in the approved route.

### Phase 5: Release Acceptance

- run contract, restart, failure, privacy, and billing negative tests;
- run explicitly authorized live subscription acceptance;
- record compatibility versions and operational recovery guidance;
- release each repository independently.

## Acceptance Criteria

- Toonflow creates images and image-first videos while Hermes is stopped.
- Hermes can supervise Toonflow using only `/control/v1`.
- Toonflow reaches providers using only `/media/v1`.
- Standard images prefer Codex subscription and use Grok Build only under the
  declared fallback policy.
- Allowed high-scale images prefer Grok Build.
- Videos use Grok Web Imagine and never the xAI REST video endpoint.
- SeedDance is absent from the active video route.
- No API key, metered API, or unknown billing transport can be selected.
- Subscription unavailability produces a clear fail-closed response.
- Provider and browser changes are confined to bridge drivers.
- Hermes and Toonflow releases do not require coordinated source changes while
  their consumed contract majors remain supported.
- Generated media, credentials, browser state, and provider diagnostics remain
  local unless Toonflow explicitly imports a selected artifact.

## Known Limitations

- Product subscriptions have quotas and product terms; they are not equivalent
  to unlimited or guaranteed automation capacity.
- Codex subscription image capabilities and Grok Build native tools may evolve.
  Driver isolation limits the resulting change to the bridge but cannot prevent
  temporary unavailability.
- Grok Web Imagine is a browser transport and is inherently more brittle than a
  documented API. Version 1 accepts this tradeoff to satisfy the no-separate-API
  billing requirement and fails closed when result association is uncertain.
- Same-host loopback deployment is the only approved version 1 topology.
  Remote multi-host deployment requires a separate security design.

## Non-Goals

- Forking or embedding Toonflow inside Hermes.
- Making Hermes a required media proxy.
- Sharing databases, ORM models, queues, or source packages.
- Reusing Hermes internal Visual Agent tool names as public contracts.
- Circumventing provider policy, moderation, quota, or subscription terms.
- Falling back to SeedDance, OpenAI API keys, xAI API keys, or other metered
  provider APIs.
- Implementing remote multi-tenant hosting in version 1.

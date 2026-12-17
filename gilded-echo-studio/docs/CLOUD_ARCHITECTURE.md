# Cloud-ready production architecture

The engine now has separate control and execution layers. Customers can eventually
use the HTTP control API from an ordinary browser, tablet or phone; production
compute stays on workers. No paid infrastructure has been provisioned. The current
supported authority is one durable host/PID realm with shared SQLite state. It can
be a Mac, a Linux CPU host, or a local Docker deployment. A remote worker fleet
needs a central transactional control/financial authority before deployment.

The subsequent [multi-tenant foundation](MULTI_TENANT_ARCHITECTURE.md) adds workspace
memberships, configurable customer allowances, an append-only credit ledger and a
sandbox billing inbox. See [subscription policy](SUBSCRIPTION_AND_USAGE_MODEL.md),
[security boundaries](SECURITY_THREAT_MODEL.md) and the
[billing eligibility review](BILLING_INTEGRATION_PLAN.md). Live billing remains disabled.

## Implemented boundaries

```mermaid
flowchart LR
    Client[Browser / tablet / phone] --> API[Optional authenticated FastAPI adapter]
    CLI[Local operator CLI] --> CP[ControlPlane use cases]
    API --> CP
    CP --> Plans[Subscription entitlements]
    CP --> Jobs[Durable jobs / events / stage checkpoints]
    CP --> Artifacts[Tenant artifact catalog]
    Worker[One-shot worker] --> Jobs
    Worker --> Providers[Registered execution / inference providers]
    Providers --> Engine[Existing studio.py stage subprocess]
    Worker --> Artifacts
    Engine --> Finance[Financial reservations / reconciliation]
    Providers --> Finance
    Artifacts --> Local[Private local storage]
    Artifacts --> S3[S3-compatible adapter]
```

`production/control.py` handles authenticated project/production access,
subscription admission, progress, pause/cancel/resume and artifact authorization.
It imports no AI model or FFmpeg renderer. `production/api.py` is a thin optional
HTTP adapter, not a dashboard. `production/jobs.py` owns durable transitions,
attempt history, worker leases and fencing. `production/worker.py` runs execution
providers and snapshots completed work. The existing `studio.py` CLI remains usable
and continues to enforce its financial and process-lifecycle controls.

### Control-plane responsibilities

| Responsibility | Implementation / boundary |
|---|---|
| Authentication | Injected `Authenticator`; strong hashed bootstrap-token adapter for local/service testing |
| Customer authorization | `Principal` scopes and tenant checks on every project, job, progress and artifact operation |
| Projects and requests | Persisted project records and immutable production configuration |
| Subscriptions | Persisted active/budget/monthly-production entitlements; atomic admission in the job-create transaction |
| Billing integration | Future authenticated payment/webhook adapter calls `StoredSubscriptions.update`; no payment provider selected |
| Usage accounting | Existing financial ledger, pricing snapshots, resource samples and cost-report artifacts |
| Scheduling | Transactional resource/environment-aware queue claims; bounded one-shot workers |
| Progress | Persisted per-stage progress and monotonic event IDs for polling |
| Administration | Audited subscription changes, financial kill/suspend controls, recovery and retention operations |

Ordinary customer principals have no default subscription in the composed service.
An explicit `platform:admin` identity can bootstrap local demonstrations. Subscription
updates require platform authority; a tenant administrator cannot increase a paid
allowance. Monthly production admission includes failed attempts, while resuming
an existing production does not allocate a second package. An inactive subscription
cannot resume unfinished compute. Human review of already completed work remains
separate from initiating more spending.

The local API token is not a production login system. Before exposing this to
customers, inject an OIDC/session authenticator, trusted tenant identity, real
subscription/webhook reconciliation, TLS and platform administration. Customers
must never supply worker credentials, filesystem paths, tenant claims, pricing
files, infrastructure configuration or shell commands.

### Execution responsibilities

| Capability | Current implementation |
|---|---|
| Research / script / storyboard generation | Provider/transport interfaces; not auto-enabled, and no unverified research generator is substituted |
| Visual acquisition / evaluation | Existing Commons/Pixabay/Openverse workflow and metered Ollama vision inside the `visuals` stage |
| Narration | Existing cached Kokoro stage; CPU-capable optional worker image |
| Transcription | Stage/provider extension point; no new model automatically downloaded or enabled |
| Image / video generation | Metered hosted-inference contract and GPU resource requirements; disabled until a provider, licence and budget are configured |
| Rendering | Existing FFmpeg/Pillow pipeline in isolated stage subprocesses |
| Thumbnails | Deterministic input-backed thumbnail provider plus existing authoring tools |
| Shorts / publishing kit / QA | Existing `shorts`, `kit` and `qa` adapters; final human review remains mandatory for customer requests |

Providers are registered by trusted server configuration. A customer cannot import
a Python module or select an arbitrary process. Unsupported capabilities fail at
admission rather than pretending generation succeeded. `InferenceTransport`
normalizes a selected provider's submission/status APIs; it must enforce the token,
request and duration bounds passed in `limits`. No paid vendor is called by default.
Ambiguous submissions are recovered through persisted receipts and provider lookup,
not blind retry. See [WORKER_LIFECYCLE.md](WORKER_LIFECYCLE.md).

Every studio stage runs in its own process, so existing mutable search globals and
loaded local models are not shared across customer productions in an API process.
CPU/filter thread budgets, memory-aware rendering and the existing hardware probes
remain active. A fresh worker uses portable cache keys; direct CLI cache conventions
remain compatible.

## Execution environments

| Environment | Support |
|---|---|
| Native Mac | Existing CLI and new local worker; native VideoToolbox detection remains available |
| Local Docker | Non-root, CPU-only Linux worker; bounded resource examples in Compose |
| Linux x86-64 / ARM64 CPU | Core image and CPU renderer; redistributable font substitutions; no Mac filesystem assumptions |
| Cloud CPU | Same worker/configuration on one authority host; cloud pricing must be configured before execution |
| On-demand GPU | Resource/provider contracts and suspended job template; supply and benchmark a matching CUDA/model image before enabling |
| Hosted inference | Vendor-neutral transport/receipt adapter with financial reservations and lookup-based recovery |

Linux cannot use Apple VideoToolbox. The CPU image explicitly selects software
encoding; optional compatible hardware remains a probe-based choice in other
configured workers. Linux fonts differ from the native Mac fonts, so pixel identity
is not claimed. Final typography, licences and actual rendered subtitles still
need QA. The core image supports pre-narrated rendering; the worker image adds
CPU Torch/Kokoro. Model weights are cached at runtime, not embedded with secrets.

## Durable storage and portability

Artifact keys have this shape:

```
tenants/<trusted-tenant>/productions/<job-id>/objects/<sha256>
```

The catalog maps logical names such as `production/captions.srt` to immutable
content keys, byte size, checksum, kind, creation/expiry dates and metadata. Quota
holds include concurrent and uncertain uploads. Replacing an artifact preserves
the previous version until the new catalog entry commits. Failed uploads retain
uncertain holds until an operator reconciles them. Garbage collection removes
unreferenced object versions after a grace period; it does not delete active
references. Retention cleanup is tenant-scoped and explicit.

Completed state uses `artifact://production/...` references and relative manifest
names. Customer inputs use `input://...`, resolve only inside an authorized input
workspace, and are checksum-verified on hydration. Source URLs/prose are not
rewritten. The worker's host paths, PIDs and commands are not customer artifact
locations. Financial production identity survives scratch relocation without
resetting budget, usage or pending exposure. Relocation is audited and refused
while execution/financial exposure is unresolved.

Raw source folders from the trusted legacy CLI are not automatically a portable
checkpoint. Import only validated source assets/manifests through the artifact
catalog; do not hand customers access to arbitrary legacy absolute paths.

Local storage publishes opaque expiring HMAC tokens, not `file://` paths.
S3-compatible storage uses private keys and short-lived SigV4 access URLs. The
backend is lazy/injectable, and real S3 requests require a financial context.
The current adapter streams single-object uploads/downloads and rejects artifacts
over 5 GB; larger deliveries need a validated multipart/segmentation adapter.
Read-time checksum verification is mandatory. Object storage credentials use the
SDK environment or workload identity, never a job payload or Docker layer.

Signed access is authorization, not a hard bandwidth cap: an S3 URL can be replayed
until expiry. Before a paid public delivery service, put an egress reservation and
metered/single-use delivery gateway in front of customer downloads. Configure
storage/API/egress prices and provider retention/version rules. The optional
S3-shaped IAM policy is a tenant-prefix template, not an applied provider policy.

## API contracts

All endpoints require an injected bearer authenticator. Responses omit worker
identities, private paths and private logs. Request bodies are bounded, stage
options are allowlisted and path/regex/series references are validated.

| Method | Route | Meaning |
|---|---|---|
| POST | `/projects` | Create an authorized project |
| POST | `/productions` | Validate, persist and queue a production; supports `Idempotency-Key` |
| GET | `/productions` | Tenant-scoped paginated list |
| GET | `/productions/{id}` | State/configuration summary and stage status |
| GET | `/productions/{id}/progress?after=N` | Progress and events after a durable event ID |
| POST | `/productions/{id}/cancel` | Request cancellation; running work acknowledges it |
| POST | `/productions/{id}/pause` | Preserve work and request pause |
| POST | `/productions/{id}/resume` | Resume/review, subject to scopes and financial reconciliation |
| GET | `/productions/{id}/artifacts` | Authorized deliverable/report metadata |
| GET | `/productions/{id}/artifacts/{artifact}` | Expiring access descriptor |
| GET | `/productions/{id}/cost-report` | Availability and checksum-identified cost-report artifact |

Cost-report retrieval returns an artifact descriptor; the same authorized artifact
access route retrieves it. Private checkpoints, financial process identities and
private logs are not exposed as customer downloads. There is no publish endpoint
or automatic dashboard. Local cost summaries and all financial administration
remain available through `finance.py`.

## State and infrastructure boundaries

SQLite WAL is the initial single-host authority, not a multi-host queue. Do not
mount it over an unsupported network filesystem or give each cloud worker a fresh
financial ledger. Workers must share one transactional job/financial authority and
consistent process ownership semantics. The optional local Compose API setup uses
one PID realm for API/worker containers. Do not mix native-Mac and container worker
recovery against the same live authority.

For a remote fleet, implement the existing control/financial ports behind an
authenticated central service/PostgreSQL authority, with fencing and in-flight
reservation tests preserved. Remote lease expiry alone cannot prove the prior
worker stopped. No current code pretends a remote PID is local or automatically
starts a duplicate paid request.

`InfrastructureProvider` defines start/stop/describe ports. It has no default paid
implementation. A provisioner must reserve the full startup/runtime/cleanup
exposure before launch, dispatch to a resource-specific worker, verify durable
checkpoint commit, and confirm teardown. Worker process exit and Kubernetes TTL
alone are not evidence that a VM/GPU node stopped billing.

## Templates, resources and costs

- `Dockerfile`: separate lightweight API, CPU core and CPU narration worker targets.
- `compose.yaml`: local worker, persistent state, CPU/RAM/PID limits, read-only root.
- `compose.api.yaml`: optional localhost-only authenticated API and shared PID realm.
- `deploy/cpu-worker.job.template.yaml` and `gpu-worker.job.template.yaml`: suspended,
  undeployed templates, finite deadlines and no automatic infrastructure retries.
- `deploy/object-storage-policy.template.json`: private tenant-prefix policy shape.
- `deploy/resource-estimate.json` and `production/planning.py`: explicit sizing/cost assumptions.

Initial CPU rendering sizing is 4 vCPUs / 8 GB RAM / 30 GB scratch, one job at a time.
These are starting assumptions, not measured throughput on a selected cloud offer.
Research/script hosted orchestration needs little local CPU; original graphics,
Kokoro CPU and FFmpeg do not require permanently allocated GPUs. GPU image/video
models may need 16–24 GB accelerator memory or more; choose only after model,
licence and quality benchmarks. Self-hosted GPU requests are platform-authorized,
not an implicit entry-tier entitlement.

No market hourly/storage/egress price is hardcoded. The default versioned pricing
registry is unpriced. `infrastructure_estimate(...)` accepts explicitly assumed
worker hours, decimal GB, retention days and egress; it returns null missing costs
rather than pretending zero spend. Worker quotes include verified minimum billing
and rounding terms. Add boot/model-download time, failed attempts, checkpoint
transfers, storage retention/versioning, idle resources, fees and commercial
licences before claiming a package cost or margin. The $1 package and 70% margin
remain unverified. See [COST_ENGINEERING.md](COST_ENGINEERING.md).

## Validation and limits

[cloud_validation.json](cloud_validation.json) records a real six-second original
render on native macOS, ARM64 Docker and an emulated Linux x86-64 core container.
All produced 1920×1080 at 30 fps, 180 decodable frames, aligned A/V and visible
sampled subtitles, then reached human review with checkpoint artifacts. This is
functional portability validation, not a cloud throughput or documentary cost
benchmark. Linux uses substitute fonts. No GPU, paid hosted inference, real remote
S3 service or paid infrastructure was provisioned for validation.

API authentication/tenant isolation and normalized hosted retry behavior are tested
offline. A full narration/model-download smoke on each Linux architecture and a
real licensed hosted/S3/GPU provider benchmark remain deployment-specific checks.

Final validation on 11 December 2026 passed all 320 automated tests. A real local
HTTP API and separate Docker worker also processed a queued reporting job through
human review to completion using a shared persistent volume and PID realm.
Unauthenticated HTTP access returned 401; cost-report discovery and signed local
artifact descriptors were verified. This check used no paid requests, exposed no
host port and stopped its API container after completion. Final worker/API/AMD64
core image builds and the combined Compose configuration passed. The validation
JSON records these results alongside the media checks.

Upstream references: [Docker platform builds](https://docs.docker.com/build/building/multi-platform/),
[CPU Torch wheels, including ARM64/x86-64](https://download.pytorch.org/whl/cpu/torch/),
[S3 PUT behavior](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/put_object.html),
[SigV4 presigned access](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/generate_presigned_url.html).

### Unverified cost sensitivity examples

The versioned `deploy/cost-scenarios.v1.json` provides **synthetic assumptions** to
show sensitivity; these are not market quotes, benchmark results or accepted
financial admission rates. The two subtotals are not verified package costs.

| Scenario assumptions | Compute | Retention | Egress | Incomplete subtotal |
|---|---:|---:|---:|---:|
| 1 worker-hour × assumed $0.10/h; 5 GB × 7/30 month × assumed $0.02/GB-month; 2 GB × assumed $0.05/GB | $0.10 | $0.0233 | $0.10 | $0.2233 |
| 3 worker-hours × assumed $0.25/h; 10 GB × 1 month × assumed $0.02/GB-month; 3 GB × assumed $0.08/GB | $0.75 | $0.20 | $0.24 | $1.19 |

Both omit unconfigured AI/licensing/API fees, shared fixed costs, payment fees,
taxes and support. Worker hours must include measured startup, retries, checkpoints
and cleanup before comparing real offers. The second example already exceeds the
$1 direct-cost target before those omissions. These examples illustrate why a low
hourly price, a faster GPU or a short local render does not establish SaaS margin.
The actual financial registry remains unpriced until real dated offers are entered.

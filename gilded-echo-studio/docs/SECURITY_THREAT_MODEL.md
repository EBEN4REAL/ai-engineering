# Security threat model

Scope: the local control service, bounded workers, financial/credit authorities,
private artifacts and future billing adapters, reviewed 11 December 2026. The
composed service is ready for local development and security testing. It is not
being exposed as a public, independently audited SaaS in this change.

## Assets, actors and trust boundaries

Protect customer scripts/media/results, memberships, model/provider credentials,
publishing credentials, provider-spend reservations, customer credits and audit
history. Assume a customer can control request JSON, filenames, uploaded bytes,
narration and search terms; third-party sites can control metadata, image pixels,
redirects and DNS. Assume webhook delivery can repeat, reorder or fail.

Only the injected authenticator establishes subject/tenant/scopes. Operator
configuration, registered providers and local Python code are trusted. Retrieved
content is evidence, never authority. No website or external document can authorize
commands, change an entitlement, enable a provider, supply an API key or publish.

```mermaid
flowchart LR
    Customer[Customer JSON / uploaded bytes] --> Service[Validated authorized service]
    Identity[Trusted authenticator] --> Service
    Service --> State[Transactional tenant / credit / job state]
    State --> Worker[Bounded worker]
    Web[Untrusted remote media / DNS] --> Guard[Public HTTPS connection guard]
    Guard --> Worker
    Worker --> Storage[Private tenant artifact catalog]
    Provider[Payment provider] --> Verify[Signature / sandbox check]
    Verify --> Inbox[Durable event inbox]
    Inbox --> Canonical[Trusted canonical reconciliation]
    Canonical --> State
```

## Threats and controls

| Threat | Implemented boundary | Remaining deployment work |
|---|---|---|
| Cross-tenant or cross-workspace object access | Principal tenant, current membership/role and scoped job/artifact lookups; inaccessible workspace rows omitted | Verify OIDC tenant selection; preserve checks in every future route |
| Owner/admin privilege escalation | Explicit role map; owner changes restricted; platform-only grants/policies; last owner protected | Account recovery/invitations/session revocation at private beta |
| Credit overspend / race | Same transaction for job creation and allowance reservations; append-only entries, immutable lots, idempotent debit/reference handling | Central transaction authority for a remote fleet |
| Provider cost abuse | Existing preventive USD/token/request/time/concurrency reservations and kill controls | Configure real rates, enforce delivery egress budgets, reconcile invoices |
| Request floods | Bounded API bodies, stage counts, input sizes, tenant claim caps; shared SQLite `RateLimiter` interface | Edge connection/body/read limits and unauthenticated IP controls before public exposure |
| Traversal, symlink escapes, arbitrary input paths | Relative-key validation, tenant namespaces, checksum materialization, `input://` references, no symlink artifacts | Keep storage private; no direct object-store/list permissions for customers |
| SSRF / metadata service access | Worker media sessions require verified HTTPS/443, reject userinfo/unsafe URLs, validate all resolved addresses, pin TCP to validated public IPs while retaining TLS hostname, revalidate redirects | Dedicated egress policy/proxy for production; permit only reviewed provider endpoints |
| DNS rebinding / proxy bypass | Address validation happens at connection creation; public IP pinning; environment proxies and disabled TLS verification rejected | Maintain compatibility tests for pinned Requests/urllib3 and network policies |
| Malicious media / decompression bombs | Upload allowlist JPEG/PNG/WAV/MP4, byte bounds, private copied snapshot, format/dimension/duration checks in a timed subprocess; parser CPU/address-space limits where supported | Decoder CVEs remain possible; per-job containers, patched OS/codecs and separate secrets/state permissions required for public uploads |
| Media-triggered network access | Lifecycle-managed worker FFmpeg inputs allow only local `file`, `pipe`, `fd`; upload MP4 probe is also protocol-limited | A file protocol is not a filesystem sandbox; isolate per-job mounts for hostile workloads |
| Shell/command injection | Fixed provider registration and argument arrays; no customer commands/env/binary paths; bounded legacy authoring paths remain trusted-only | Never add `shell=True`, execute generated Python, or pass customer filter expressions |
| Prompt injection in documents/images | Explicit untrusted-evidence system policy, JSON data wrapper for vision context, schema validation, no model-selected executable tools | Prompt text is not a proof against injection; fact checking and human review remain required |
| API key / signed URL leakage | Credential-like input rejected, structured recursive redaction, URL userinfo/query removal, private logs, no secrets in Docker build args or job config | Pattern redaction cannot identify every arbitrary secret; keep secrets out of model content at source and rotate exposed keys |
| Forged/replayed/reordered payment events | Sandbox signature/timestamp verification, raw-body digest, unique provider/event ID, canonical fetch, immutable customer binding, monotonic object versions, effect and acknowledgement in one transaction | Provider-specific signature algorithm, secret rotation, reconciliation and tax/payment policy verification before live adapter |
| Worker loss / duplicate paid work | Fenced leases, process ownership checks, persistent receipts/checkpoints, uncertain exposure retained | Confirm remote shutdown before takeover; no separate per-worker credit/financial databases |
| Tampered audit / local administrator | SQL triggers prevent update/delete of credit entries/audit; grants include actor/reason/reference | Database owner can bypass local controls; encrypted backups and external audit retention before larger-scale operation |
| Dependency supply chain | Versioned requirements and executable vulnerability scan; scanner errors/unverifiable packages fail incomplete | Hash/source/model licence verification and container OS scanning before release |

## Configuration and secret handling

Inject credentials through environment or mounted secret files. API bootstrap token
and local download-signing key require strong injected values. Workload identity
or SDK environment owns S3 credentials; a production payload cannot choose them.
Tenant settings only select allowlisted performance/retention policy, not arbitrary
environment variables, credential files, URLs or executable locations.

Customer-facing job responses and progress are redacted. JSON artifact publishing
also redacts secret fields and credential URL material. Worker logs and checkpoints
remain private artifact kinds. Operators must still avoid printing full request
headers, environment dictionaries, SDK exceptions with credentials or model prompts
containing secrets. Exposed download descriptors intentionally contain a scoped
expiring credential and must not be copied into public analytics/logs.

## Upload and external provider policy

`ControlPlane.attach_input` authorizes the workspace, takes a private snapshot,
validates it, and commits while holding the job transaction so a worker cannot
claim a half-updated input set. It is a local service interface, not an enabled
HTTP upload endpoint. Archives, SVG, playlists, executable documents and generic
remote upload URLs are refused. Uploaded bytes must also fit the artifact storage
quota. Commercial authorization/licensing still requires the existing QA process.

The upload parser subprocess uses no inherited API keys and a finite timeout.
Linux applies an address-space limit; macOS relies on CPU/time/dimension limits and
does not claim an effective Python address-space limit. Docker CPU/RAM/PID bounds
provide another layer. No native parser is guaranteed safe against all malformed
input. Do not expose native local rendering to hostile public uploads.

Media request guarding is enabled by workers with `GILDED_ECHO_UNTRUSTED_MEDIA=1`.
It applies to the existing metered media sessions and `financial.http_get`, not to
the trusted local Ollama endpoint. Hosted AI credentials/endpoints come only from
registered trusted adapters; financial admission and premium-credit conversion
must pass before calls. No premium generation provider is auto-enabled.

## Rate limiting

Supply a trusted limits file to enable the shared fixed-window limiter in the
composed local service:

```bash
export GILDED_ECHO_RATE_LIMITS_FILE=config/rate_limits.example.json
# Supply the workspace/project from your isolated local setup:
.venv/bin/python -m production project --state output/my-saas-test --tenant demo --workspace WORKSPACE_ID 'Rate-limited project'
```

The example defines create/write/upload action quotas. There is no default
commercial request allowance. Direct Python services can inject a different
`RateLimiter`. Unauthenticated connection/read flooding and bulk download metering
belong at the future public API/delivery edge; the local bootstrap API is not that
edge. A fixed-window limiter permits bursts around a boundary and is not a global
distributed rate service.

## Dependency checks

```bash
python3 -m venv .security-venv
.security-venv/bin/python -m pip install -r requirements-security.txt
.security-venv/bin/python security_audit.py --inventory-python .venv/bin/python --output output/security/dependency_audit.json
.venv/bin/python -m pytest tests/test_saas.py tests/test_cloud.py tests/test_finance.py -q
```

The auditor enumerates every distribution installed in the target interpreter,
then queries advisories without installing/resolving production dependencies.
Its exit codes are 0 for a complete scan with no reported findings, 1 for complete
findings, and 2 for incomplete/error coverage. A non-PyPI language model remains an
explicit coverage gap; it is never silently ignored to produce a passing report.
This scan excludes operating-system packages, model weights and dependencies in
other images/environments. Scan each release image and verify model provenance
separately. See the captured [validation record](saas_validation.json).

The local scan found advisories in the pre-existing `setuptools` 79.0.1. The runtime
and requirements now select 84.2.1; a subsequent scan records the remaining coverage
gap. The fix was selected from actual advisory remediation versions and the
[published release](https://pypi.org/project/setuptools/), not a claim that a future
scan will stay clear. `pip-audit` behavior and limits are documented by
[its maintainers](https://github.com/pypa/pip-audit).

## Private-beta gates

Before public traffic: integrate verified identity/session handling and real payment
eligibility; centralize any multi-host transactions; isolate customer workers and
secrets; require configured edge rate/egress controls; validate release-image OS and
Python dependencies plus model licences/provenance; exercise tenant abuse, backup,
recovery and payment reconciliation tests. These are deployment boundaries, not
new enterprise features being enabled now.

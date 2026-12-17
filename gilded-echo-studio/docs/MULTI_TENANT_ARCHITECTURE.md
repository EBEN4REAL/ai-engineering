# Multi-tenant foundations

Implemented 11 December 2026. This is a local, single-authority foundation for the
existing engine. It creates no customer dashboard, password system, checkout,
payment account or paid infrastructure. See [CLOUD_ARCHITECTURE.md](CLOUD_ARCHITECTURE.md)
for the current SQLite/PID boundary and remote-fleet requirements.

## Ownership and domain model

An organization is the tenant and billing boundary. A workspace is an authorization
boundary inside it. Users are identified by a trusted external subject, not an
email supplied with a production. Every new customer project has a workspace and
creator; its productions inherit that workspace and capture the requesting subject.
Tenant identity comes from `Principal`, never a request body.

| Domain object | Foundation / minimum fields |
|---|---|
| User | `saas_users`: external subject, active state, created time; no passwords or OAuth credentials |
| Organization | `tenant_organizations`: tenant ID, name, created time |
| Workspace | `workspaces`: ID, tenant, name, policy extension field |
| Membership | Tenant, workspace, subject, role, active state; unique workspace/subject |
| Role | Owner, admin, editor, viewer; small explicit action map in `production/tenancy.py` |
| Channel profile | Design-only extension: tenant/workspace, name, language, approved voice/branding reference; no account tokens |
| Project | Existing project plus workspace and `created_by` |
| Production | Current customer aggregate is the existing immutable production request and output manifest; one durable job per production |
| Production job | Existing job ID, tenant/project/workspace, `requested_by`, state, environment, budget, configuration, checkpoints, errors |
| Production stage | Existing ordered stage specs, attempts, status, progress, usage and checkpoints |
| Media asset | Existing artifact catalog: tenant/job, logical name, kind, checksum, size, expiry, metadata and private object key |
| Subscription plan | Versioned JSON registry: supported billing intervals, allowance units and protective limits; no default commercial plan |
| Subscription | Tenant, immutable plan snapshot, status, funded period, interval, monotonic revision, cancel-at-period-end intent |
| Usage allowance | Expiring credit lot and job reservation allocated from it; cycle grants have explicit nonoverlapping windows |
| Credit transaction | Append-only grant, usage debit or restoration; actor, reason, reference, original debit where applicable |
| Cost record | Existing provider financial ledger and report; USD/provider charges remain separate from customer credits |
| Publishing destination | Design-only extension: tenant/workspace, platform, channel identifier, secret-manager reference, allowed actions; no publishing enabled |
| Audit event | Append-only tenant, actor, action, redacted details and creation time |

Separate production revisions, cross-project asset libraries and publishing accounts
are deferred until the engine needs them. A publishing destination must require a
separate explicit publish permission and confirmation; production completion never
publishes a video. No media or channel profile establishes commercial licence rights.

## Service authorization

`ControlPlane` checks coarse token scopes **and** current workspace membership for
create/read/progress/cancel/pause/resume/approval/input/artifact/cost operations.
Role permissions cannot be enlarged by putting `admin` in a customer payload.
The principal is injected by a trusted authenticator; the composed API still uses
an explicit local bootstrap operator token. A private-beta identity adapter must
map a verified external subject and selected tenant to this principal.

| Role | Permissions |
|---|---|
| Owner | Read, produce, edit projects, control jobs, approve outputs, manage memberships |
| Admin | Same operational permissions; cannot create/remove owners without owner authority |
| Editor | Read, create projects/productions, pause/cancel/resume and attach inputs; cannot approve final exports or manage members |
| Viewer | Read productions, progress, reports and permitted artifacts |

Only `platform:admin` can provision organizations, change funded entitlements,
grant/restore credits, set tenant resource policy or inspect foundation audit
records. An ordinary workspace owner cannot mint credit or raise a plan's limits.
The last active workspace owner cannot be removed. Membership revocation takes
effect on the next service access; it does not silently cancel a previously
admitted organization job. An authorized owner/operator can cancel that job.

Every storage lookup checks tenant and job. The service checks workspace access
before issuing an artifact descriptor. Listing skips inaccessible workspaces.
Pagination operates over tenant rows, so a page can contain fewer visible results
than its requested limit. No cross-tenant totals or private worker logs are exposed.

## Namespaces, policies and quotas

Storage remains `tenants/<tenant>/productions/<job>/objects/<sha256>`. Checksums do
not imply global customer deduplication: storage and caches stay tenant-scoped.
Worker scratch is job-private. Customer files use authorized `input://` references;
worker paths, commands and environment variables are rejected in customer scripts.

`TenantAccess.configure` allowlists production profiles and retention ceilings and
sets upload-size and concurrent-job caps. Claims check the tenant running-job cap
inside the queue transaction. `ArtifactStore.set_quota` supplies the existing
tenant storage quota, including in-flight/uncertain uploads. These are trusted
operator methods, not customer-editable configuration. Secrets and model/provider
endpoints are never tenant production settings. Provider spend limits remain in
the separate financial authority, even when a customer has sufficient credits.

New customer requests in the composed service require a configured SaaS plan and
workspace. Earlier unscoped local projects are retained for the platform operator;
no migration assigns them to arbitrary customers. Existing local `studio.py`
commands and the legacy operator subscription controls remain available.

## Local use

```bash
# Isolated synthetic noncash records; no worker or payment starts:
.venv/bin/python -m production.saas init-demo --state output/my-saas-test
.venv/bin/python -m production.saas usage --state output/my-saas-test

# Use workspace_id printed by init-demo:
.venv/bin/python -m production project --state output/my-saas-test --tenant demo --workspace WORKSPACE_ID 'My project'
.venv/bin/python -m production create --state output/my-saas-test --tenant demo --project PROJECT_ID --script scripts/rise-and-fall-of-nokia.json --reserve-seconds 1200 --profile balanced

# Original six-second media through the real renderer and credit meter:
.venv/bin/python -m production.smoke --state output/my-saas-render --saas
```

Use a new state directory for each `init-demo` or SaaS smoke; existing tenants and
failed attempts are preserved. The demo plan is a clearly labelled test fixture,
not a subscription offer. Its one-day funded period deliberately expires quickly.
The smoke reaches human review and records generated duration; completion requires
an authorized review transition. See [SUBSCRIPTION_AND_USAGE_MODEL.md](SUBSCRIPTION_AND_USAGE_MODEL.md).

The local operator CLI has platform authority. To test customer behavior, inject
`Principal('demo', 'demo-owner', scopes)` into the service and supply the required
coarse scopes, or run `tests/test_saas.py`. Do not put customer credentials in a
script. Project API creation now accepts `workspace_id`; production creation
accepts `reserved_output_seconds` and `premium_credits`.

## Deployment boundary

SQLite transactions serialize reservations and admission on one authority host.
They do not make separate worker databases or remote network filesystems safe.
Before a multi-host beta, move these same transactions and checks behind the
central authenticated authority described in the cloud architecture. Backup credit,
job and financial state consistently. A local database owner can ultimately alter
database files; append-only SQL triggers protect application operations and are
not an externally notarized audit trail.

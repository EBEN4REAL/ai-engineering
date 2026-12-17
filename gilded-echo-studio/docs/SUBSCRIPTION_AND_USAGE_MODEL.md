# Subscription and usage accounting

Customer credits and provider costs are different ledgers. Credits authorize a
customer's allowance; `costs/` reserves actual/estimated provider USD exposure.
Both must admit an expensive operation. Neither the proposed $9.99 price nor the
$1 package target is a verified commercial cost or an enabled offer.

## Configuration and units

`config/subscription_plans.v1.json` is versioned and deliberately has no plans.
`config/subscription_plans.example.json` is an explicit local synthetic fixture.
`PlanRegistry` validates supported monthly/annual intervals, integer allowances,
maximum output per production, premium credits per job, stage/concurrency bounds
and a provider-spend ceiling. Plan changes do not rewrite existing snapshots.
Subscription prices, payment currency and provider price IDs belong to the future
verified billing catalog; no subscription charge is hardcoded or collected here.

The two allowance metrics are integer `production_seconds` and integer
`premium_credits`. Reports display seconds divided by 60 as minutes. Each output
duration is rounded up to a second, preventing fractional-unit undercharging.
Production USD ceilings still come from configured plans and financial policy;
the stricter cap wins. Premium credit conversion is explicitly configured in the
trusted hosted provider adapter, independent of its actual provider price.

`CreditLedger.assign` records status, billing interval, funded start/end, revision,
cancel-at-end intent and a plan snapshot. It grants no credit. `cycle` grants the
snapshot's allowance for an explicitly supplied funded window. Annual subscriptions
can have monthly allowance windows inside their annual funded period; the future
reconciler owns calendar boundaries and scheduling. It must not mint all annual
allowances up front unless the commercial plan explicitly promises that policy.

Repeated cycle/reference delivery is idempotent. Overlapping windows are rejected,
including after an upgrade. A top-up uses `grant` with a unique verified payment or
operator reference, explicit metric, amount, expiry, actor and reason. Credits are
not money and cannot be withdrawn. Sandbox grants do not evidence payment.

## Concurrent reservation and measurement

The job-create transaction validates tenant/workspace, active subscription and
limits, then reserves seconds and any premium credits from unexpired credit lots.
Lots with earliest expiry are allocated first. Job creation and every reservation
commit or roll back together. Available credit is:

```
sum(unexpired append-only entries) - sum(active unconsumed reservations)
```

`BEGIN IMMEDIATE` serializes concurrent requests and credit grants on the local
authority. No mutable remaining-balance field is authoritative. The same production
idempotency key and configuration return the same job without reserving again.
Changing that configuration conflicts. A request omitting its seconds bound
reserves the plan's configured maximum; a caller cannot reserve zero seconds to
get unrestricted rendering.

After a stage, the worker probes `production.mp4` and the primary Shorts files,
checksums them and meters unique logical-name/content versions before publishing
them. Intermediates and a Short's alternate cover copy are not counted again.
Identical cached content on resume is free of another customer generation debit.
A changed output version counts as additional generated output. Only the latest
version of each logical output counts as completed after authorized final review.
Adapters producing different output layouts must implement equivalent metering
before being enabled; arbitrary custom generated-media layouts are not silently
considered covered by this initial studio adapter.

The worker stops new stages when the funded subscription or held allowances expire
or are suspended. An in-flight operation may finish and still requires accounting.
Output that exceeds its reservation is measured, retained privately as a checkpoint
and blocks progress; it is not published as a customer deliverable or allowed to
make the balance negative. This is a post-generation guard, not a claim of perfect
pre-render duration prediction. Existing financial/time/token/resource limits
bound work before generation. A future private-beta duration planner should reject
oversized narration before rendering as well.

`CreditLedger.extend` can allocate more available credit to a stopped production
with platform authority and a reason. Expired holds are retired, never silently
converted into current-month credits. Existing provider budget/exposure must also
be reconciled before resume. Hosted image/video operations require an explicit
credit conversion and debit once per stable provider-request identity before
submission. Unknown outcomes retain that debit pending review; receipts prevent
paid resubmission on retry.

## Lifecycle policy

| Event | Implemented credit / admission policy |
|---|---|
| Queued or running | Hold the maximum admitted allowance; other jobs cannot spend it |
| Pause or retry | Keep the same job/holds, output records and receipt identities |
| Failure/cancellation | Preserve generated debits and unused holds for resume; no automatic regrant |
| Close failed/cancelled job | Audited platform `release` frees only unused reservation; closed holds cannot reopen |
| Generated output | Debit its reserved seconds once per content version; generated usage includes failed/over-limit measured outputs |
| Approved completion | Mark latest outputs completed and release unused reservation |
| Platform-caused defect | Optional audited `restore` references a real original debit, bounded by its amount; repeated references are idempotent |
| Expired grant | Excluded from new availability; restoration retains original expiry, preventing an expired-credit renewal exploit |
| Failed payment / past due / unpaid | No new production or unfinished-work resume; admitted workers stop at their next check |
| Immediate cancellation | `cancelled` status blocks execution; existing artifacts remain subject to access/retention policy |
| Cancel at period end | Active through the funded end; no implicit renewal grant |
| Upgrade | Apply verified higher-revision plan when effective; an explicit delta grant is needed for added credit |
| Downgrade | Reconciler applies at the promised effective boundary; no retroactive destruction of generated assets or rewriting prior ledger entries |

All administrator credit restoration is distinct from a cash refund. A provider
refund, chargeback or reversal must be reconciled before a future adapter decides
whether to freeze a subscription or adjust unused entitlement. Do not auto-refund
ambiguous paid operations or credit an entire package after a partly successful job.
Subscription transitions are revision-checked; scheduling and prorations are future
billing-adapter responsibilities, not implied payment features.

## Local operator interfaces

`TenantAccess.provision`, `membership`, `configure`, `CreditLedger.assign`, `cycle`,
`grant`, `extend`, `release` and `restore` require trusted principals and audit
reasons where money-like units change. `summary(principal)` always uses that
principal's tenant. These are Python service interfaces, not unauthenticated HTTP
administration endpoints.

```python
from pathlib import Path
import time
from production.__main__ import components
from production.contracts import Principal
from production.credits import PlanRegistry

jobs, artifacts, service = components(Path('output/example-saas'))
operator = Principal('example', 'trusted-operator', frozenset({'admin', 'platform:admin'}))
workspace = service.access.provision(operator, 'example', 'Example', 'verified-user-subject')
plan = PlanRegistry('config/subscription_plans.example.json').get('local_demo')
start = int(time.time())
end = start + 86400  # short synthetic local window, not a commercial billing cycle
book = service.subscription.ledger
book.assign(operator, 'example', plan, interval='monthly', start=start, end=end,
            reason='Synthetic local development only')
book.cycle(operator, 'example', start=start, end=end, reference='local-cycle',
           reason='Noncash fixture allowance')
print(book.summary(operator))
```

Tests exercise simultaneous admission, atomic rollback, duplicate requests,
generation/completion distinction, expiry, restoration bounds, premium reuse,
closed jobs and tenant isolation:

```bash
.venv/bin/python -m pytest tests/test_saas.py tests/test_finance.py -q
```

The existing [cost benchmark procedure](COST_ENGINEERING.md) still measures real
provider and infrastructure costs. A customer minute consumed is not a measured
provider charge, and zero paid API calls in a local test does not establish SaaS margin.

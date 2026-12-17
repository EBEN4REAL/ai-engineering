# Cost engineering and financial safety

The $1 standard-package cost and 70% contribution margin are engineering targets,
not measured commercial results. The proposed $9.99 subscription must fund its
**full** allowance, failed attempts, retention, delivery and allocated overhead.
The standard package is a 15-minute documentary plus five one-minute Shorts.
There is no unlimited generation entitlement.

## What is implemented

`costs/ledger.py` stores production identities, jobs, reservations, reconciled
operations, pricing snapshots, alerts and administrative audit records in SQLite.
`BEGIN IMMEDIATE` serializes admission and budget checks across threads/processes.
`costs/runtime.py` connects this authority to the existing `studio.py` pipeline:

- Reserve worker execution before a stage; measure its actual wall time afterward.
- Meter process-tree CPU seconds and sampled peak resident memory independently.
- Reserve input/output token bounds before LLM calls, and vision request/token
  bounds before vision inference. Provider token counters replace bounds when
  available; otherwise the reservation remains a labelled upper-bound estimate.
- Meter Kokoro narration requests, characters and generated audio seconds.
- Record vision, narration, segment, export and Short cache hits. Avoided usage is
  measurable; dollar savings require a matching dated rate, and remain estimates.
- Meter external HTTP attempts, retry counts, provider request quotas and bounded
  source-media download bytes. HTTP library retries are disabled in the metered
  adapter; retries happen explicitly inside the financial gate.
- Meter encoded video seconds and distinguish muxing from actual encoders.
- Produce a storage snapshot, measured long-form/Short durations, stage/provider
  totals, failed-attempt costs, reservations, assumptions and coverage exclusions.
- Persist `cost_report.json` and `cost_report.md` after production commands,
  including failures. Existing unmetered history is not fabricated or backfilled.

Kinds such as `transcription`, `image_generation`, `video_generation`,
`media_licensing`, `bandwidth`, `storage` and `temporary_infrastructure` are supported
by the same operation interface. There are no live hosted transcription/image/video
providers or delivery/storage billing services in this repository. Their usage is
not inferred from unrelated local measurements. Future adapters must supply actual
quantities and use the reservation interface before making a billable request.

GPU duration is null unless an adapter supplies measured `gpu_seconds`. Metal GPU
percentages are not GPU billing hours. Peak RSS is a sample, not an allocator trace
or GB-seconds measurement. Download body bytes are measured for source media;
there is no implemented delivery layer from which to measure customer egress.

## Prices and assumptions

The default registry is `config/pricing.v1.json`. It deliberately contains **no
market rates** and no selected worker offer. Select another with:

```bash
export GILDED_ECHO_PRICING_REGISTRY=/absolute/path/to/pricing.production.v2.json
.venv/bin/python finance.py --registry "$GILDED_ECHO_PRICING_REGISTRY" validate-pricing
```

Each rate requires `provider`, `kind`, `metric`, `usd_per_unit`, `effective_date`
and `source`. Rates are per individual unit: divide a per-million token quote by
1,000,000 before entering it. Both input and output rates belong to an LLM kind.
Local model provider identities are `ollama/<model-name>`, such as
`ollama/gemma3:4b`. The cloud worker uses `cloud_worker.provider`, `usd_per_hour`,
`effective_date` and `source`. Set the worker's `billing_quantum_seconds` and
`minimum_billable_seconds` from its offer, and mark `billing_terms_verified=true`
only after checking those terms. Unverified billing terms cannot produce a cloud
quote. Worker estimates round up to that billing quantum/minimum per stage, a
conservative allocation when stages share a worker. Fixed costs use `fixed_monthly` rows containing
`provider`, `usd`, `effective_date` and `source`.

Use dated commercial agreements or provider quotes, including their billing
rounding/minimums and region. Enter applicable commercial licences explicitly as
`media_licensing` operations. Published unit prices and worker projections are
**estimates**, not actual invoice charges. Registry content is snapshotted by SHA-256
on every operation. Reusing a registry version with different content is refused;
create a new version instead. Do not edit a registry while a worker is using it.

Actual charges require a provider response/invoice reference and a cost-source
classification. Reconciliation replaces the corresponding estimate in totals; it
never adds the estimate a second time. Failed requests may still be billable.
A timeout without a provider response retains its entire reservation as uncertain.
Reservations never expire automatically after a crash or at midnight.

For local runs, CPU/inference usage is recorded without inventing a provider bill.
A configured worker quote can project the same observed wall time into a cloud
scenario; it is not proof that that worker will run at the Mac's speed. Cloud runs
must set `GILDED_ECHO_EXECUTION_KIND=cloud`; without a worker quote they fail closed
before a stage starts. Set `GILDED_ECHO_AI_BILLING=external` for a paid model
endpoint; missing provider/model rates prevent the request. `local` is the default
for the existing Ollama integration. In cloud mode, nonpremium API/media retrieval
also needs a configured rate, including an explicit dated zero rate if the agreement
permits free retrieval. Unpriced network operations fail closed there.

`coverage_complete` defaults false. `total_production_cost_usd`, verified package
cost and full-cost-per-minute stay null when coverage is incomplete. The separately
labelled `known_cost_subtotal_usd` is only what was recorded. To mark estimate
coverage complete, an operator must explicitly set
`all_variable_cost_categories_covered=true` and
`commercial_licensing_verified=true` in the registry, configure worker/provider
rates, resolve outstanding reservations and include storage, delivery and other
variable charges. Coverage completeness still does not make estimates actual
charges. A standard-package unit cost additionally requires measured 900 s of
long-form output and five Shorts totalling 300 s; a partial test is not extrapolated.

## Preventive limits

`config/financial_policy.v1.json` contains conservative **engineering safety caps**,
not subscription entitlements or verified costs. Defaults include:

| Control | Default |
|---|---:|
| Production monetary exposure | $1 |
| Tenant daily / monthly monetary exposure | $5 / $20 |
| Cumulative production wall time, including failed attempts | 7,200 s |
| Maximum stage wall time | 7,200 s, reduced to remaining allowance |
| Tenant daily / monthly wall time | 14,400 / 28,800 s |
| Tenant daily / monthly new production starts | 2 / 4 |
| Simultaneous production stages, tenant and global | 1 / 1 |
| Retries per HTTP request or source retrieval | 3 |
| Input / output token allowance per production | 200,000 / 30,000 |
| LLM / vision / external API attempts per production | 100 / 250 / 1,500 |
| Source media download allowance per production | 2 GB |
| Premium image / video generation | Disabled, quota zero |

Daily and monthly quota buckets use UTC request admission dates. In-flight and
uncertain exposure from older buckets still counts against current admission.
Limits are per tenant except the explicit global concurrency limit. Production IDs
are stable per output folder; a tenant cannot reuse another tenant's ID/folder.
Failures and retries count toward consumption. Time and request limits also bound
local runs where no direct monetary charge is recorded.

Override the policy through `GILDED_ECHO_FINANCIAL_POLICY`. Changes are operator
configuration changes: keep policies under version control and validate them with
an isolated production before rollout. Smaller policy caps do not remove existing
commitments. Multi-configuration performance benchmarks consume production starts;
use a separate, finite operator benchmarking policy and ledger for those tests.
Never loosen customer limits just to make a benchmark pass.

Pending reservations are counted in the same transaction as the new reservation.
Usage above a declared upper bound is recorded, raises an alert, and blocks further
spending. Bound every paid adapter's output duration/tokens/requests through the
provider's own request parameters as well. Software cannot retroactively prevent a
provider charge that exceeded its promised bound; it can preserve the charge and
stop the next request. Media downloads reserve their size bound plus one 64 KiB
read chunk before downloading, allowing safe accounting of size-limit overshoot.

When a limit stops a job, completed media and cache checkpoints remain. The reason
and unresolved reservations go to `.gilded_echo/finance_checkpoint.json` and the
cost report. This is an intentional financial stop, not a transient error to retry
unboundedly.

## Commands

Normal production commands now meter automatically:

```bash
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile balanced
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json shorts --profile eco
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json cost

# Monthly summaries use the common ledger and UTC request month:
.venv/bin/python finance.py monthly --month 2026-12 --tenant local --output /tmp/monthly-costs.json
.venv/bin/python finance.py report --root output/productions/the-rise-and-fall-of-nokia
```

The common ledger defaults to `output/finance/ledger.sqlite3`; override with
`GILDED_ECHO_FINANCE_DB`. Provider credentials are not recorded. A real deployment
must not let customers choose tenant IDs, ledger paths, policies or pricing files.
The current CLI is a trusted local operator boundary, not a customer API.

Full-allowance profitability scenarios require explicit package cost, fixed cost,
subscriber count and fees. This command's values are **hypothetical inputs**, not
observed Gilded Echo production prices or provider quotes:

```bash
.venv/bin/python finance.py project --subscription 9.99 --packages 1 --package-cost 1 --fixed-monthly 10 --subscribers 100 --fees-per-subscription 0.50
```

It calculates full-allowance contribution and a 70% margin cost ceiling ($2.997 of
all-in cost per $9.99 of assumed revenue). Taxes, support, refunds and unconfigured
licensing are excluded unless the operator includes them in scenario inputs. The
$1 package target alone does not establish subscription profitability.

## Administrative stop, resume and reconciliation

Administrative CLI actions require OS ownership of the finance database and an
actor/reason, and create audit records. They do not display interactive approval
prompts. Read the production ID from `cost_report.json`:

```bash
.venv/bin/python finance.py suspend --actor operator --reason 'Investigating abnormal consumption'
.venv/bin/python finance.py kill --production PRODUCTION_ID --actor operator --reason 'Stop this production'
# Undo those specific controls after investigation:
.venv/bin/python finance.py kill --production PRODUCTION_ID --off --actor operator --reason 'Investigation complete'
.venv/bin/python finance.py suspend --off --actor operator --reason 'Admission may resume'
# Increase an individual production's budget, retaining tenant daily/monthly caps:
.venv/bin/python finance.py topup --production PRODUCTION_ID --amount 0.25 --actor operator --reason 'Approved additional allowance'
.venv/bin/python finance.py resume --production PRODUCTION_ID --actor operator --reason 'Using ECO after reconciliation'
```

Suspension blocks new stages; a production kill interrupts an active stage on the
next supervisor check (normally within 0.5 s, plus cleanup time). Only the current
application process receives the supervisor signal. Existing lifecycle code stops
its registered children and preserves completed files. No unrelated processes or
thermal/fan protections are changed.

After a worker is lost, inspect the ledger's job record and provider history:

```bash
.venv/bin/python finance.py recover-job --job JOB_ID --actor operator --reason 'Worker confirmed lost'
.venv/bin/python finance.py reconcile --reservation RESERVATION_ID --units '{"input_tokens":100,"output_tokens":20}' --actual-usd 0.01 --actual-cost-source provider_invoice --provider-reference INVOICE_LINE_ID --actor operator --reason 'Matched provider invoice'
```

The reconciliation amount above is command syntax, not a quoted provider price.
Use `--confirmed-no-charge --failed` only with evidence the request was not billed.
Recovery refuses to replace a live job. It never clears uncertain exposure; explicit
reconciliation or additional authorized budget is required. Choosing a cheaper
configuration does not erase money already spent. Daily/monthly limits may also
need an audited operator policy update before work can resume.

Premium image/video generation needs all three gates: an enabled policy with
nonzero quotas, a production-specific administrative grant, and an adapter call
with `premium_authorized=True`. It also needs a configured price:

```bash
.venv/bin/python finance.py authorize-premium --production PRODUCTION_ID --actor operator --reason 'Explicitly authorized footage allowance'
```

Budget thresholds, overdrafts, rejected reservations and stop reasons are stored in
`alerts` and included in reports. These are structured local alerts. An operations
service can poll them; no email, Slack or external alert message is sent here.

## Adapter contract

Use the same reservation/reconciliation gate for every future paid integration:

```python
from costs import runtime as financial

with financial.operation(
    "provider/model-version", "llm",
    {"input_tokens": bounded_input_tokens, "output_tokens": maximum_output_tokens},
    billing="external", idempotency_key=persisted_attempt_id,
) as usage:
    response = provider_call(max_output_tokens=maximum_output_tokens,
                             idempotency_key=persisted_attempt_id)
    usage.record(
        {"input_tokens": response.input_tokens, "output_tokens": response.output_tokens},
        actual_usd=response.reported_cost_if_available,
        actual_cost_source="provider_response",
        provider_reference=response.request_id,
    )
```

The provider itself must support idempotency or status lookup before a lost request
is resubmitted. The ledger refuses a duplicate attempt key; it does not secretly
call a provider twice or manufacture a response. If no actual charge is returned,
record measured usage with `actual_usd=None` and let the pinned registry estimate
it. Use `image_generation_requests`, `video_generation_requests`, `api_requests`,
`download_bytes`, `gb_month`, `egress_bytes`, `gpu_seconds` or vendor-specific units
as appropriate. Request dimensions need upper bounds **before** the call. A model
name or prompt alone is not a cost bound.

## Next-documentary cost benchmark

1. Create a finished, licence-checked script for the next documentary. Author one
   15-minute documentary and five one-minute Shorts, or record the actual variant
   explicitly. Preserve research/factual review and editorial QA.
2. Select an actual on-demand CPU/GPU worker offer, region and billing granularity.
   Enter a new dated pricing registry, applicable model/media licence fees, storage
   retention assumptions and delivery rates. Keep missing rates unpriced. Do not
   reserve or leave a permanent GPU server running.
3. Use a dedicated finite policy and ledger so experimental runs cannot consume or
   reset customer allowance. Set `GILDED_ECHO_EXECUTION_KIND=local` on this Mac, or
   `cloud` on the selected worker. Export the same registry and policy variables
   for every CLI stage. Capture the script and source asset hashes.
4. Run `voice`, `visuals`, `render`, `kit`, `shorts`, and `qa` through `studio.py`.
   Record controlled retries/failures in the same ledger. Keep failed attempts;
   do not delete them from the cost denominator. Record narration, HTTP/API, model
   calls and render/CPU observations. Model preload/download time belongs to worker
   duration and temporary infrastructure, not an uncharged perpetual service.
5. Generate `cost_report.json`. Rerun unchanged work to measure actual cache reuse.
   Report avoided calls/encoded seconds separately from any estimated dollar
   savings. Benchmark hardware/software alternatives for quality and elapsed time,
   not just provider hourly price.
6. On the actual cloud worker, repeat with identical inputs and collect provider
   request IDs, token counts, measured accelerator usage, invoice/billing-export
   entries and failed-attempt charges. Reconcile estimates to those entries.
   A Mac-to-cloud projection does not replace this run.
7. Measure retained bytes over the chosen retention period (GB-month), upload and
   delivery egress bytes, object/API operations and ephemeral setup/teardown charges.
   Attribute shared asset storage once at infrastructure level, retaining per-video
   licence/attribution records. Record commercial software/font/model/media expenses.
8. Generate the monthly summary. Evaluate the $9.99 plan at 100% allowance use with
   measured variable costs, allocated fixed costs, fees, refunds and support.
   Compare multiple subscriber counts, cache hit rates, worker cold starts and
   failure rates. Verify whether direct package cost is below $1 and whether the
   contribution target holds; leave both unverified when data are missing.
9. Scale workers to zero after queue completion and explicitly verify teardown.
   Do not treat a billing alert as admission control. Review open reservations and
   alerts before increasing allowances or enabling premium footage.

```bash
export GILDED_ECHO_FINANCE_DB=/absolute/path/to/next-documentary/ledger.sqlite3
export GILDED_ECHO_PRICING_REGISTRY=/absolute/path/to/pricing.production.v2.json
export GILDED_ECHO_FINANCIAL_POLICY=/absolute/path/to/finite-benchmark-policy.json
export GILDED_ECHO_EXECUTION_KIND=local
.venv/bin/python studio.py scripts/NEXT_DOCUMENTARY.json voice --profile balanced
.venv/bin/python studio.py scripts/NEXT_DOCUMENTARY.json visuals --contact 'YOUR_WIKIMEDIA_CONTACT' --profile balanced
.venv/bin/python studio.py scripts/NEXT_DOCUMENTARY.json render --profile balanced
.venv/bin/python studio.py scripts/NEXT_DOCUMENTARY.json shorts --profile balanced
.venv/bin/python studio.py scripts/NEXT_DOCUMENTARY.json qa --profile balanced
.venv/bin/python studio.py scripts/NEXT_DOCUMENTARY.json cost
.venv/bin/python finance.py monthly --month 2026-12 --output /tmp/next-documentary-monthly.json
.venv/bin/python -m pytest tests/test_finance.py -q
```

## Deployment boundary

This implementation is a **single-authority, single-host** foundation: processes
share one SQLite database and its filesystem locks. Do not give separate cloud
workers separate ledger files or place SQLite WAL on an unsupported network
filesystem and assume account-wide limits hold. Before a multi-host SaaS rollout,
move admission/reservation transactions behind one authenticated central service
or a transactional PostgreSQL authority with equivalent tests. Authenticate tenants
and administrators there, and keep paid-provider credentials on trusted workers.
The OS-owner CLI is not a substitute for SaaS authentication.

On-demand CPU workers, shared content-addressed assets, cached responses, original
programmatic graphics, bounded fallback search and the existing ECO/BALANCED
renderer are preferred initial paths. A GPU worker must have a measured throughput
advantage that exceeds its startup, minimum billing and storage/egress costs. No
cloud resources were provisioned and no paid model/footage calls were made to
implement or test this system.

`config/financial_policy.benchmark.v1.json` is an explicit finite operator policy
for multi-configuration performance experiments: eight daily and sixteen monthly
production starts, with finite execution limits. Monetary caps and disabled premium
generation remain unchanged. Use it only with an isolated operator ledger, never
as an automatic override when a customer exhausts an allowance.

## Local validation example

[cost_report.local_validation.json](cost_report.local_validation.json) is a real
report from isolated cached Shorts-stage executions. The 46 s output existed
before these metered reruns; its original encoding cost is not backfilled. The
report therefore has incomplete coverage and a null total/package cost. It does
not demonstrate a $1 documentary package. Provider calls, tariffs and invoice
charges in the automated tests are synthetic fixtures, not commercial results.

Legacy environment-priced `usage_report` scenarios remain labelled undated,
unverified and non-authoritative for compatibility. They cannot supply rates or
funds to the new financial ledger. Use `cost_report.json` for the dated registry,
reservations and reconciliation status.

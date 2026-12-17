# Commercial readiness report

Assessment date: 11 December 2026, Africa/Lagos.

**Classification: Internal production ready — restricted, operator-supervised use.**
This supports local engineering production using authorized inputs and review.
It does not certify private beta, public launch, a cloud fleet or a completed
commercial documentary. The third documentary is **not started**: no exact topic/
configuration was supplied. No substitute topic was selected, no content was
published and no paid infrastructure was provisioned.

Current machine-readable findings and actual test/build/check results are in
[readiness_evidence/validation.json](readiness_evidence/validation.json).

## Implementation and architecture

| Created | Purpose |
|---|---|
| `production/preflight.py`, `preflight.py` | Stage-aware checks and a nonzero refusal before expensive work |
| `config/preflight.v1.json` | Versioned configurable resource assumptions; no claimed guaranteed throughput |
| `production/reporting.py` | Evidence-only production/performance/quality report bundle |
| `production_benchmark.py` | Explicit script/budget, Balanced default, stage checkpoints, verified resume and controlled timing |
| `tests/test_readiness.py` | Resource, budget, cache, failure, reporting and runner admission regressions |
| `tools/validate_readiness_fixture.py` | Real decode, report, synchronization and blocked-delivery verification of original engineering fixtures |
| This report, beta/limitations documents and `readiness_evidence/` | Human and machine-readable review evidence |

Modified integration points are `studio.py`, `costs/runtime.py`,
`production/providers.py`, `production/worker.py`, `production/execution.py`, `content/packages.py` and
`Dockerfile`. The control plane, financial authority, tenant/workspace model and
existing CLI remain in place. Preflight does not reserve spending; atomic operation
admission remains authoritative against concurrent requests and in-flight exposure.

The engine now stops when critical preflight checks fail. Blocked QA returns an
error; a controlled benchmark also stops when the QA target is not ready for human
review. Missing visuals remain checkpointed and stop production instead of becoming
placeholder exports. Original graphics/cached visuals do not initialize an unused
external retriever. Model/voice/media permissions remain distinct from availability.
Malformed nested configuration and invalid timeline durations return a critical
preflight report. The local executor now supports an omitted launch observer and
terminates its own child when an observer fails; real subprocess tests cover both.

Per-stage records retain measured wall/CPU time, sampled memory and available GPU/
thermal observations. GPU attribution limitations are explicit. Normal production
and worker checkpoints generate:

1. `production_manifest.json`
2. `performance_report.json`
3. `cost_report.json`
4. `quality_report.json`
5. `compliance_report.json`
6. `publishing_manifest.json`

These files report missing/blocked/not-evaluated states honestly; their existence
does not imply completion or commercial approval. Quality reporting preserves the
actual QA evidence and leaves human editorial approval false until the appropriate
external editorial workflow supplies it. Publishing stays disabled.

## Preflight coverage

Preflight validates the supplied script/stages, required modules, tool features,
bounded encoder probes, available memory and effective container limits, disk
capacity, writable output ancestry, upstream checkpoints, model-cache availability,
selected inference host, API credential presence/contact, applicable provider
permissions, budget caps, administrative controls and unresolved financial exposure.
It never downloads or loads a model or performs paid inference. Valid narration
caches avoid requiring unused weights; historical identity gaps still remain in
the compliance package.

The environment-only check deliberately returns `can_start_production: false`:
machine capability without a selected script is not production authorization.
Current native observations include 24 GiB memory and a successful VideoToolbox
probe; free memory/disk are time-sensitive snapshots recorded in JSON. Hardware
availability is not a claim it improves every workload or clears codec obligations.

## Tests and actual findings

The final suite passed **508 tests in 29.45 seconds**, up from 465 passing baseline
tests. Native and all three container `pip check` commands passed. Core, worker and
API images built for Linux ARM64; base Compose and its merged API override validate.
No paid cloud execution or x86-64 validation is claimed.

The checks exposed financial-stop precedence regressions and legacy visual cache
records without a `spec` field. These were corrected: a preflight budget stop
records the financial checkpoint, completed outputs survive, and incomplete cache
records become cache misses. Final review also found an unset launch observer in
the controlled runner; real subprocess tests now verify normal execution and owned
process cleanup when observers fail. A retained failing-test log and final passing
results are linked in the validation evidence; failures were not suppressed.

Native original-fixture rendering took **47.0 s**, with **129.4 CPU s** and **911 MB**
sampled peak RSS; Linux ARM64 Docker rendering took **55.3 s**, **138.2 CPU s** and
**1,210 MB**. Both fixtures used Eco/software encoding and produced decodable
six-second 1920×1080 H.264/AAC output with a zero reported audio/video start offset.
These distinct-environment measurements are functional evidence, not a before/after
optimization comparison, speech synchronization proof or a Balanced full-film
benchmark. Both reached `awaiting_approval`, with six reports; quality remained
`NOT_EVALUATED` and commercial delivery/completion remained blocked. Diagnostic
reports were accessible; the publishing package was correctly withheld.

The Python advisory lookup inspected the installed environment but skipped the
separately distributed `en-core-web-sm` 3.8.0 model. Its result is **incomplete**,
not “zero vulnerabilities” or a security certification. Unscanned native/model/
container surfaces remain part of the release gates.

Existing local tests cover budget reservation/concurrency, retries and failed jobs,
tenant isolation, cancellation/recovery, cache/provenance integrity, publication
gates, credits, packages and schedules. Functional original six-second fixtures
exercise the real renderer and package stage; they are not substituted for the
third documentary or its narration/research/editorial review.

## Performance and financial findings

The previous controlled renderer comparison used **20.35 seconds** of identical
Nokia-derived inputs. Its recorded legacy render was 69.8 s and Balanced render
16.5 s on that fixture. Those are historical measurements under their stated code,
cache and encoder conditions, not a forecast for a new film. See
[performance_report.json](performance_report.json). No direct third-documentary
comparison is claimed before identical baseline evidence exists.

The $1 standard-package and 70% margin objectives remain **unverified targets**.
The default pricing registry has no provider/worker prices. Unknown full cost,
cloud cost, GPU seconds and historical charges remain null where unmeasured.
Known subtotals and actual provider-reported amounts stay separate from estimates
and local resource consumption. Failed attempts and uncertain exposure are retained.
Current finite safety limits are unchanged and do not imply the proposed weekly
throughput is funded.

## Exact local commands

Commands use the user's actual supplied configuration; `USER_APPROVED_CONFIG.json`
is a placeholder, not a selected topic. The $1 example is the current configured
maximum, not a verified film cost. A larger cap needs a deliberate policy/financial
change; the runner will not silently raise it.

```bash
# Review only; no documentary selected or production stage started.
.venv/bin/python preflight.py --environment-only --stages render,package --profile balanced --out output/preflight/environment.json

# After the user provides the actual configuration and finite budget:
export GILDED_ECHO_OUTPUT_ROOT="$PWD/output/third-documentary-benchmark"
.venv/bin/python preflight.py --script USER_APPROVED_CONFIG.json --benchmark --profile balanced --budget-usd 1.00 --contact 'ACTUAL_CONTACT' --out output/preflight/third-documentary.json
.venv/bin/python production_benchmark.py --script USER_APPROVED_CONFIG.json --profile balanced --budget-usd 1.00 --contact 'ACTUAL_CONTACT'

# Resume only verified completed stages with the same inputs/configuration.
.venv/bin/python production_benchmark.py --script USER_APPROVED_CONFIG.json --profile balanced --budget-usd 1.00 --contact 'ACTUAL_CONTACT' --resume

# Existing CLI remains supported, with the same preflight/financial protections.
.venv/bin/python studio.py USER_APPROVED_CONFIG.json render --profile balanced --budget-usd 1.00
.venv/bin/python studio.py USER_APPROVED_CONFIG.json cost

# Resource profiles remain explicit and configurable (Balanced is the default).
.venv/bin/python studio.py USER_APPROVED_CONFIG.json render --profile eco --budget-usd 1.00
.venv/bin/python studio.py USER_APPROVED_CONFIG.json render --profile performance --budget-usd 1.00

# Reproduce automated verification without a cloud subscription.
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
.security-venv/bin/python security_audit.py --inventory-python .venv/bin/python --output docs/readiness_evidence/dependency_audit.json
docker build --target core -t gilded-echo:core .
docker build --target worker -t gilded-echo:worker .
docker build --target api -t gilded-echo:api .
docker compose -f compose.yaml config --quiet
docker compose -f compose.yaml -f compose.api.yaml config --quiet
```

`compose.api.yaml` is an override merged with `compose.yaml`, not a standalone
project. Container preflight needs a writable state path, for example
`python preflight.py --environment-only --stages render,package --root /state/production`
inside the documented container with `/state` mounted. A read-only `/app` default
correctly fails and preserves existing files.

Controlled resume permits a changed root `editorial_review` assessment after
playback and reruns QA only. Narration, visuals, actual production settings and
completed output hashes remain bound to the original run.

Keep completed artifacts on critical failure. Use the audited reconciliation/
kill/resume commands in [COST_ENGINEERING.md](COST_ENGINEERING.md) for ambiguous
exposure. Do not delete checkpoints, fabricate receipts or bypass licensing to make
the benchmark pass. A local synthetic smoke test is documented in
[CONTENT_MANAGEMENT.md](CONTENT_MANAGEMENT.md); it is never the requested third film.

## Remaining risks, deferred work and next steps

The exact topic/configuration and budget scope are still needed for the controlled
documentary. Applicable model/voice/provider grants and asset rights must be
resolved before commercial operations. The full film needs independent research,
actual playback, standalone Shorts evaluation and human editorial approval.

Real customer authentication/billing, eligible payment accounts, deployed tenant
boundaries, central cloud execution, verified unit economics, live platform OAuth/
publishing/analytics and broader security assurance remain deferred. No automatic
launch, deployment, provider approval or publication is implied by this review.
Use [PRIVATE_BETA_READINESS.md](PRIVATE_BETA_READINESS.md) as the release gate and
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) as the explicit risk register.

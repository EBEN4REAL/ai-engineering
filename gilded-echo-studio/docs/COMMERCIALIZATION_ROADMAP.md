# Commercialization roadmap

Date: 10 December 2026. Assumptions:

- One solo technical founder.
- No funding and no infrastructure budget.
- The MacBook Pro M4 Pro (24 GB) is the only machine.
- The pricing hypotheses are Starter $9.99, Creator $19.99, Professional $39.99 and Agency $99.99 a month. **None is validated.**

Grounded in [COMMERCIAL_READINESS_AUDIT.md](COMMERCIAL_READINESS_AUDIT.md) and [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md).

## 1. What to do now, before beta, and after paying customers

| When | Item | Why | Cost |
|---|---|---|---|
| **Essential now** | Put the project under version control; back up scripts and deliverables off the laptop | No history or rollback today; one disk holds every finished video | $0 |
| | `settings.py`, `doctor.py`, `ProductionError`, `plan_render`, `prune`, `usage`, single licence policy in the authoring helper | Mac-only assumptions, hour-long failures, unmeasured costs | **Done** |
| | Script schema v1 with up-front validation and confined paths | Errors surface mid-render today; a hard prerequisite for accepting any external script | $0 |
| | Relative paths in `picks.json` and cache keys (one-time migration) | Productions can't move to another folder, machine or object store | $0 |
| | Licence gate and attribution record for thumbnails | Thumbnails accept any image today | $0 |
| | Software licence inventory: fonts, ffmpeg/x264, GPL Python packages, model weights, provider API terms | Unknown legal exposure | $0 (your time) |
| | Measure automated-authoring token cost on 3 topics | The largest unknown in unit economics | Free tiers or your own key, a few runs |
| **Before private beta** | SQLite job store, `worker.py`, tenant model, quotas | Customers' productions must queue, retry and be metered | $0 |
| | Storage port (`LocalStorage`) with retention; delivery by signed link | Customers need downloads; disk must not grow without bound | $0 |
| | Brand kit per tenant; OFL font set; Gilded Echo becomes tenant #1 | Today every output is Gilded Echo-branded | $0 |
| | Minimal HTTP API + server-rendered web UI: upload or edit a script, run, review QA, download | Beta users can't use a CLI | $0 (runs on the Mac) |
| | Authentication by invitation; terms of service, privacy notice, licence attestation for uploads, takedown process | Legal minimum to let anyone else use it | $0 (your time); legal review if affordable |
| | Structured JSON logs with tenant, production and job IDs | Supporting other people's failures | $0 |
| | Container image + CI running tests and `doctor` with OFL fonts on Linux | Proves the code runs off the Mac | $0 (free tiers) |
| **Defer until paying customers** | Billing integration; plan enforcement tied to payments | Nothing to bill before value is proven | % of revenue |
| | S3-compatible object storage; cloud CPU workers scaled by queue depth | Only when the Mac's capacity or uptime is the bottleneck | Pay-as-you-go |
| | Postgres; multi-node job leasing | Only when more than one machine writes state | |
| | Legal opinions (H.264 patents, fonts, GPL distribution if anything ships to customers) | Needed before charging at scale | Paid |
| | Team accounts, agency multi-brand, SSO, more languages, more providers, analytics per tenant | Growth features | |
| **Never (without new evidence)** | Kubernetes, microservices, a message broker, a GPU fleet, paid monitoring | The measured workload doesn't need them | |

## 2. Phases and exit criteria

### Phase 0: Foundations (now; $0)

- **Deliverables:** the "essential now" rows above.
- **Exit criteria:**
  - CI is green.
  - `doctor` passes on the Mac and in a Linux container using OFL fonts.
  - Nokia, moved to another folder, re-renders **nothing**.
  - A deliberately broken script lists all its problems in one pass.
  - The authoring token cost per 20-minute script is measured.

### Phase 1: Private beta (5–15 hand-picked creators; the Mac is the worker; free or nominal price)

- **Deliverables:** the "before private beta" rows.
- **Delivery to beta users:**
  - The Mac makes only **outbound** connections: it polls a job API, or uses an outbound-only tunnel. Never open inbound ports on the laptop.
  - Large files move through the storage port.
- **Exit criteria:**
  - 20 or more beta productions pass the QA gate with no engineering intervention.
  - The measured cost per output minute includes the LLM.
  - At least 10 structured willingness-to-pay conversations are held.
  - The failure rate per stage is known.
  - No unresolved licence findings.

### Phase 2: Paid launch

- **Deliverables:**
  - Billing. Consider a merchant-of-record provider: for a solo founder selling worldwide, it handles VAT and sales tax.
  - Plans derived from §4.
  - Object storage and on-demand cloud CPU workers.
  - Backups, an incident runbook, and the completed legal opinions.
- **Exit criteria:**
  - Gross margin per plan is positive at measured costs, including payment fees and the failure and re-run rate.
  - Paying customers renew.

### Phase 3: Scale (after paying customers)

Agency features, more providers and languages, per-tenant YouTube analytics (with the tenant's own OAuth authorisation), and quality and cost optimisation (TD-09).

## 3. Measured unit costs (inputs to pricing)

Source: the Nokia production (19.9 minutes, five Shorts), measured on the M4 Pro (14 cores, 24 GB). See `output/productions/the-rise-and-fall-of-nokia/usage_report.md`.

| Quantity | Measured |
|---|---:|
| Machine time, one clean pass (longest logged run per step + voice benchmark) | **≈71 min** per 20-min documentary + 5 Shorts (≈3.6 machine-minutes per finished minute) |
| Machine time including Nokia's real edit-and-re-render iterations (all logged runs) | ≈135 min (≈1.9× a clean pass) |
| Render share | 61.5 min of the 71 (87%) |
| Voice | 2.4 min (Apple GPU) / 2.9 min (CPU) per 20 min of narration |
| Deliverables kept | 2.31 GB per documentary package |
| Working files at peak | 15.6 GB, of which 12.2 GB is render cache (prunable after delivery; 4.3 GB was already stale) |
| GPU required | No |
| **Not yet measured** | Authoring (LLM tokens), a cold `visuals` run, the speed of a Linux cloud CPU relative to the M4 Pro |

**Capacity of the Mac alone:** 1,440 minutes a day ÷ 71 ≈ 20 documentaries a day at 100% use. At a realistic 50% (it is also the development machine, and iterations happen) that is about **10 a day, ≈300 twenty-minute documentaries a month**. That is derived arithmetic, not a load test. The private beta needs no cloud compute at all.

## 4. Pricing validation method

Cost of one production:

```
cost = machine_hours × P_machine                       (≈1.18 h per 20-min package; ×1.9 with iterations)
     + deliverable_GB × retention_months × P_storage   (2.31 GB)
     + working_GB × days_kept/30 × P_storage           (up to 13.3 GB, pruned after delivery)
     + delivered_GB × P_egress                         (≥2.31 GB per download)
     + LLM_tokens × P_token                            (unknown: measure, or customer brings own key)
     + payment fees                                     (percentage + fixed per transaction: check the provider's price list)
```

Sensitivity of the compute line alone. **The prices below are hypothetical inputs for illustration, not quotes.** Replace them with a real offer, after benchmarking that offer's machine against the M4 Pro.

| Hypothetical price per machine-hour (M4 Pro-equivalent throughput) | Compute per 20-min package, clean pass | With 1.9× iterations |
|---:|---:|---:|
| 0.10 | 0.12 | 0.22 |
| 0.25 | 0.30 | 0.56 |
| 0.50 | 0.59 | 1.12 |
| 1.00 | 1.18 | 2.25 |

Financial admission and production cost reports now use the versioned pricing registry and ledger described in [COST_ENGINEERING.md](COST_ENGINEERING.md). Run `studio.py <script> cost`. The old environment-priced `usage` report remains an explicitly unverified compatibility scenario and is not used for billing or admission.

Implications for the plan hypotheses, as directions to test rather than conclusions:

1. **Price on output minutes, not "videos".**
   - Cost scales with minutes rendered: a 60-second Short costs a small fraction of a 20-minute documentary (Nokia's five Shorts took 3.5 minutes in total).
   - Plans could include N documentary minutes plus Shorts, with top-up credits.
2. **Authoring decides whether $9.99 can work.**
   - If customers write or edit their own scripts, or bring their own LLM key, compute and storage are likely small next to $9.99. Verify with real prices.
   - If the plan includes automated research and scripting on a hosted frontier model, token costs could dominate. Measure before promising it on low tiers.
3. **Fixed payment fees hurt the lowest tier most.** A per-transaction fixed fee is a much larger share of $9.99 than of $39.99. Consider annual billing, or folding Starter into a free trial plus Creator.
4. **Storage is a retention policy, not a cost law.**
   - Keep deliverables for a plan-defined period.
   - Prune render caches after delivery.
   - Delivering by signed link from storage priced for low egress keeps the per-download cost down.
5. **Re-renders are a real cost.** Nokia's iterations nearly doubled its machine time. Include an iteration allowance in each plan, or charge re-renders against minutes.

Before any price goes live: run 3 or more productions end to end through the beta path, record their usage reports with real unit prices, add payment fees and the measured failure and re-run rate, and set prices for a target gross margin you choose.

## 5. Demand validation at no cost

- Run Gilded Echo itself as the public proof: the channel's own documentaries, and their analytics with your permission, are the product demo.
- Hold structured interviews with faceless-channel creators and small agencies: what they pay today (tools, editors, voice, stock), their time per video, and their tolerance for review steps.
- Keep a waitlist page with a plain description and an honest sample video. Measure sign-ups, not stated intent alone.
- Never promise monetization outcomes. YouTube's policies on mass-produced and inauthentic content make "push-button channels" a risk for customers. The studio's research, licence and QA gates are the honest differentiator.

## 6. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Automated authoring can't reach Nokia quality at an affordable token cost | High | High | Beta as assisted authoring + BYO key; measure tokens; keep humans in the review loop (QA gate already requires it) |
| Provider terms (Pixabay, Wikimedia) restrict multi-user use or volume | Medium | High | Review the terms now; per-instance rate limiting; add more public-domain institutional providers |
| Customers use the tool for low-value mass uploads and get demonetized | Medium | High (reputation) | Originality gates, research manifests, quotas, acceptable-use policy |
| Customer-uploaded media infringes copyright | Medium | Medium | Licence attestation, takedown process, attribution manifest per production |
| The Mac is a single point of failure (hardware, travel, sleep) | High during beta | Medium | Off-laptop backups; job state in SQLite (resumable); `caffeinate`; cloud worker image ready but off |
| Founder bandwidth | High | High | Strict "essential now" scope; no features before beta exit criteria |
| Font, codec or GPL issues found late | Medium | Medium | Licence inventory now; OFL fonts; legal opinion before paid launch |

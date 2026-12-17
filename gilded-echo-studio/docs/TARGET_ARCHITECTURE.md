# Target architecture

Date: 10 December 2026. Historical target architecture, except where marked **implemented**.

The durable control/worker/storage implementation and its current deployment boundaries are now documented in [CLOUD_ARCHITECTURE.md](CLOUD_ARCHITECTURE.md), [WORKER_LIFECYCLE.md](WORKER_LIFECYCLE.md), and [COST_ENGINEERING.md](COST_ENGINEERING.md). These supersede the earlier automatic lease-retry and libx264-only proposals below.
Evidence for every choice is in [COMMERCIAL_READINESS_AUDIT.md](COMMERCIAL_READINESS_AUDIT.md). The decisions are recorded in [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md).

## 1. Goals and constraints

- **Hardware and budget:**
  - Production runs on the founder's MacBook Pro (M4 Pro, 24 GB) at zero infrastructure cost, now and during the private beta.
  - The same code runs unchanged on a Linux CPU worker later. No GPU is required: voice runs at 0.15× real time on CPU.
- **Architecture:**
  - One codebase: a **modular monolith**, with independently runnable workers.
  - No microservices, no Kubernetes and no message broker until load proves the need.
- **Behaviour:**
  - Every stage is idempotent and resumable. It records what it consumed, what it produced, how long it took and on what machine.
  - The editorial, licensing and QA guarantees in CLAUDE.md §§7–23 apply to every customer production. A customer's video can't skip the publish gate.

## 2. Shape

```
                  ┌──────────────────────────── entry points ────────────────────────────┐
                  │  CLI (studio.py, today)     worker (pulls jobs)     API (beta: small HTTP) │
                  └───────────────┬───────────────────────┬──────────────────────┬─────────┘
                                  ▼                       ▼                      ▼
   application  ┌──────────────────────────────────────────────────────────────────────────┐
   (use cases)  │  create production · run stage · plan render · assemble · package ·       │
                │  QA gate · usage/cost · prune/retention                                    │
                └───────────────┬──────────────────────────────────────────────┬────────────┘
                                ▼                                              ▼
   domain       ┌───────────────────────────────┐      ports  ┌───────────────────────────────┐
   (pure)       │ Script (schema v1), Beat,     │  ◄────────► │ TTS · AssetProvider · LLM ·    │
                │ Timeline, Shot, Cut, Caption, │             │ Vision · Storage · JobStore ·  │
                │ RenderPlan, Claim, Licence    │             │ Encoder · Clock · Logger       │
                │ policy, QA rules              │             └──────────────┬────────────────┘
                └───────────────────────────────┘                            ▼
   adapters                       Kokoro · Commons · Pixabay · Openverse · LOC · NARA · Ollama ·
                                  hosted-LLM (BYO key) · LocalStorage · S3-compatible storage ·
                                  SQLite job store · Postgres job store · ffmpeg/libx264
```

The dependency rule: domain ← application ← adapters and entry points. The domain imports nothing from adapters. Adapters are chosen in one composition root, driven by `settings.py`.

## 3. Proposed package layout

The move happens gradually, one stage at a time (§10). Today's files map onto the layout like this:

```
gilded_echo/
  domain/
    script.py        Script/Beat/Visual models + JSON-schema validation      ← studio.beats_of, docstring contract
    timeline.py      timeline, captions, cut points, shots                    ← studio.fill_times … shots_of
    render_plan.py   RenderPlan, Job, clip naming                             ← studio.plan_render  (implemented, in studio.py)
    licences.py      the single licence policy                                ← manifests.licence_status (+ retriever, FREE_LICENSES)
    qa_rules.py      pure checks on frames/metrics                            ← qa.py pure functions
  stages/            one module per stage: voice, score, visuals, review, render, kit, shorts, qa, usage
  ports.py           Protocols: TTS, AssetProvider, LLM, Vision, Storage, JobStore, Encoder
  adapters/
    tts_kokoro.py  assets_commons.py  assets_pixabay.py  assets_openverse.py  llm_ollama.py  llm_api.py
    storage_local.py  storage_s3.py  jobs_sqlite.py  encoder_ffmpeg.py
  graphics/          ← graphics.py (split by card type later; VERSION stays the cache key)
  settings.py  errors.py  doctor.py  usage.py                                   (implemented at top level)
  cli.py  worker.py  api.py
legacy/              unreachable modules, moved once the project is under version control
```

## 4. Production state: durable, explicit, idempotent

Today a production's state is its folder. The target keeps the files, because they are the cache, and adds a small database that records what happened.

| Entity | Fields (essentials) |
|---|---|
| `tenant` | id, name, plan, brand kit, quotas, created |
| `production` | id, tenant_id, slug, script_digest, schema_version, status, created, delivered |
| `stage_run` | id, production_id, stage, input_digest, status (queued/running/ok/failed/cancelled), attempt, worker, machine, started, finished, seconds, error |
| `job` | id, stage_run_id, kind (e.g. `render_shot`), payload (JSON), output_key, lease_owner, lease_expires, attempts, status |
| `artifact` | production_id, key (relative), digest, bytes, kind (deliverable/cache/source), created, expires |
| `usage_event` | tenant_id, production_id, metric (machine_seconds, storage_gb_month, llm_tokens, downloads), quantity, at |

- **Store:** SQLite in WAL mode, one file, zero cost. It serves the Mac and the private beta. Move to Postgres only when more than one machine writes job state (ADR-006).
- **Idempotency:**
  - A stage's `input_digest` is the digest of everything it reads. That extends today's per-file digests to the stage level.
  - Re-running a stage with the same digest and existing artifacts is a no-op.
  - Jobs write to a temporary `.part` key and rename on success (already done for clips, finals and Shorts).
- **Retries:** jobs hold a lease, and an expired lease returns the job to the queue. `ProductionError` (bad input) is not retried. Infrastructure errors (network, a killed process) are retried with backoff, up to N attempts.

## 5. Jobs and workers

```
create production ─► stage_run(voice) ─► stage_run(visuals) ─► stage_run(render)
                                                               │  plan_render → N × render_shot jobs   (parallel, any worker)
                                                               │  → assemble job (chapters, concat, mux) (one worker)
                                                               ▼
                                         stage_run(kit) ─► stage_run(shorts) ─► stage_run(qa) ─► review/approve ─► deliver
```

- **Stateless workers:**
  - A worker leases a job, pulls its inputs into a scratch folder, runs it, uploads the outputs, records artifacts and usage, and releases the lease.
  - Scratch is per job and deleted afterwards.
  - Workers keep no state between jobs, except read-only caches: model weights and a content-addressed media cache.
- **Local mode (now):**
  - The job runner is in-process (today's `ProcessPoolExecutor`), and storage is the local disk.
  - `studio.py` keeps its current commands. They become thin wrappers that create stage runs and run them inline.
- **Concurrency:**
  - One heavy model per machine at a time (CLAUDE.md §20).
  - Render parallelism is set as workers × encoder threads ≤ cores. Today 5 workers each let x264 choose its own thread count, so the cores are oversubscribed and nobody tunes it.
- **Budgets:** each job carries limits (wall time, disk and downloads). A production carries a plan-derived budget: output minutes, render minutes and LLM tokens.

## 6. Storage abstraction

```python
class Storage(Protocol):
    def get(self, key: str, dest: Path) -> Path: ...
    def put(self, src: Path, key: str) -> None: ...          # atomic: write .part, then rename/commit
    def exists(self, key: str) -> bool: ...
    def size(self, key: str) -> int: ...
    def list(self, prefix: str) -> Iterator[str]: ...
    def delete(self, key: str) -> None: ...
    def url(self, key: str, expires: int) -> str: ...         # signed download link for delivery
```

- **Keys:** relative to the tenant and production, in the form `tenants/{tenant}/productions/{production}/{render|visuals|beats|deliverables}/…`. No absolute paths in any manifest. That requires migrating `picks.json` and the chapter-card cache keys (TD-06).
- **Shared media cache:** licensed downloads are keyed by provider and asset ID, so two tenants using the same Commons file download it once. The attribution stays per production.
- **Retention:**
  - Deliverables are kept for the plan's retention period.
  - The render cache is pruned automatically N days after delivery, using `prune`'s plan-aware logic (implemented, manual for now).
  - Source media follows the provider's caching terms.
- **Adapters:**
  - `LocalStorage` (now).
  - An S3-compatible adapter (beta or paid launch). Any provider with an S3 API qualifies. Choose by storage and egress price at that time, because delivery of about 2.3 GB per documentary makes egress a real cost.

## 7. Providers behind ports

| Port | Adapters now | Later | Notes |
|---|---|---|---|
| TTS | Kokoro (local) | other open-weight voices; premium voices only if a plan pays for them | Device chosen by `settings.resolve_device` (**implemented**) |
| AssetProvider | Commons (exact title), Pixabay (exact ID) | Openverse, Library of Congress, NARA, Met, AIC | Each adapter returns normalised `Asset` with a licence, attribution, source URL and page ID; one licence policy decides; a rate limiter and response cache per provider instance |
| LLM | none in the live pipeline | Ollama (local, assistive tasks); hosted API with the **customer's own key** in beta; bundled only after token costs are measured | Every call metered in `usage_event` |
| Vision | Ollama `gemma3:4b` (search fallback) | same | Constructed lazily: not in the Commons client's constructor |
| Encoder | ffmpeg libx264 | VideoToolbox for intermediates if quality holds (measure) | Final deliverable stays libx264 until measured otherwise |

## 8. Multi-tenancy (designed now, built for beta)

- **Tenant ID everywhere:** every row, storage key, log line and usage event carries `tenant_id`.
- **No process-global mutable state:**
  - Search configuration moves from `cinematic_v2` module globals into a per-production object.
  - Caches are content-addressed, not keyed by tenant, so sharing them is safe.
- **Brand kit per tenant:** logo, palette, fonts (openly licensed, or uploaded by the tenant with a licence attestation), voice, kicker, CTA phrases and end card. It replaces today's Gilded Echo defaults. Gilded Echo becomes tenant #1 and the reference customer.
- **Quotas:** output minutes, concurrent productions, storage and LLM tokens per plan, enforced when a production is created and when each stage starts.
- **Isolation:** a per-job scratch folder under a tenant-specific root, and no paths from customer input. Script paths are validated and confined to the tenant's own storage keys.

## 9. Cross-cutting concerns

- **Configuration (implemented):**
  - `settings.py` builds a frozen `Settings` from environment variables, with Mac defaults.
  - Secrets are read on demand by `settings.secret()` and never stored on the object or logged.
  - Per-tenant settings will live in the database. Customer API keys are stored encrypted, with the key held outside the database.
- **Errors (implemented):** `errors.ProductionError` covers bad input or an unrecoverable step, and is not retried. Anything else counts as infrastructure and is retried by the job runner.
- **Logging:**
  - Structured JSON lines with `tenant_id`, `production_id`, `stage`, `job_id`, `event`, `seconds` and `bytes`. Human-readable console output is kept for the CLI.
  - `production_log.json` now records machine and worker count (**implemented**). It becomes `stage_run` rows.
- **Observability:** stage durations, queue depth, cache hit rate, failures by reason, and cost per production. Each one is a view over `stage_run`/`usage_event`, not a paid monitoring service.
- **Preflight (implemented):** `doctor.py` checks tools, filters, encoders, fonts, voice, keys, disk, memory and the output folder. A worker runs it at start-up and refuses jobs it can't complete.
- **Security:**
  - schema validation of scripts;
  - confined paths;
  - regex limits;
  - download-host allowlist;
  - per-job resource limits;
  - Pillow decompression-bomb limits;
  - authentication with short-lived tokens;
  - an audit log of who did what;
  - least-privilege storage credentials per environment.
- **Cost awareness (implemented foundation):**
  - `studio.py … usage` reports machine time per stage and storage by part, and money only when unit prices are configured.
  - Plans are priced from these measurements (roadmap §4).

## 10. Migration path (no rewrite)

Each step is shippable on its own and keeps `studio.py` commands working.

1. **Done in this pass:** settings, doctor, errors, the render plan, prune, usage, and the single licence policy in the authoring helper.
2. **Version control and CI.** Add a Git repository, then a CI job running `pytest` and `doctor` in a container with OFL fonts.
3. **Script schema v1.** Validate up front; add `schema_version`; confine paths. It reports every problem in one pass instead of failing mid-render.
4. **Relative paths.** Store paths relative to the production in `picks.json` and in cache keys, with a one-time migration that rewrites keys without re-rendering. Then productions can move.
5. **Extract providers.** Move Commons and Pixabay out of `studio.py` and `cinematic_v2` into adapters behind `AssetProvider`. Per-production search config replaces the module globals. Quarantine legacy modules in `legacy/`.
6. **Job store + worker.** A SQLite job store; `worker.py` leases `render_shot` jobs (from `plan_render`) and stage jobs; the CLI enqueues and runs inline by default.
7. **Storage port.** `LocalStorage` first, then the S3-compatible adapter, with retention rules.
8. **Tenant model, brand kits, quotas, a small HTTP API and a minimal web UI.** This makes the private beta possible.
9. **Billing integration, legal items and cloud CPU workers** scaled by queue depth. Paid launch.

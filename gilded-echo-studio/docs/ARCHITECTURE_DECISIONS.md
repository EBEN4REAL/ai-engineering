# Architecture decision records

Each record gives the context, the decision, the consequences and a status:

- **Accepted:** applies now.
- **Implemented:** in the code, with tests.
- **Proposed:** the intended direction, to be confirmed when its phase starts.
- **Superseded:** replaced by a later record.

Add new records at the end. Never rewrite an accepted one; supersede it.

---

## ADR-001: Modular monolith with independently runnable workers

- **Status:** Accepted (10 December 2026).
- **Context:**
  - One founder, no infrastructure budget, one machine.
  - The workload is CPU-bound batch media processing: ≈71 machine-minutes per 20-minute documentary, 87% of it rendering.
  - Rendering already splits into independent clip jobs.
- **Decision:**
  - One Python codebase, layered as domain → application → ports/adapters → entry points (CLI, worker, API).
  - Workers are the same code started in a different mode.
  - No microservices, no Kubernetes, no message broker.
- **Consequences:**
  - One deployable artifact and one test suite; refactoring stays cheap.
  - Scaling means running more worker processes or machines against a shared job store.
  - Revisit only if a measured bottleneck can't be solved by more workers.

## ADR-002: The script JSON is the production contract

- **Status:** Accepted. Schema v1 is proposed (TD-11).
- **Context:** Every stage reads `scripts/<slug>.json`, which holds beats, visuals, cuts, graphics, research claims, packaging and Shorts. Whoever authors it (a person, an assistant, an LLM, a future editor UI), the rest of the pipeline is deterministic.
- **Decision:**
  - Keep the script as the single source of truth for a production.
  - Version it (`schema_version`), validate it completely before the first stage, and treat customer-provided scripts as untrusted input: confined paths, bounded regexes and sizes.
- **Consequences:**
  - Authoring and production are decoupled, so they can be priced and improved separately.
  - The schema is a public interface and needs migration rules.

## ADR-003: Content-addressed, idempotent stage outputs

- **Status:** Accepted (formalises existing practice).
- **Context:**
  - Beats, picks, clips, chapters and Shorts are already named or keyed by a digest of their inputs.
  - Finished outputs are written via `.part` files and renamed when complete.
  - Lengths are verified at every level. This was added after a truncated clip from an interrupted render shifted the picture 59 s off the narration.
- **Decision:**
  - Every stage and job output is keyed by the digest of its inputs. Re-running with the same inputs is a no-op if the output exists and verifies.
  - Outputs become visible only when complete.
- **Consequences:**
  - Safe retries and resumable workers.
  - Shared caches across tenants are possible for licensed source media.
  - Cache keys must not contain machine-specific data. Today they contain absolute paths (TD-06), which must be fixed before storage moves.

## ADR-004: Configuration from the environment through `settings.py`; secrets read on demand

- **Status:** Implemented.
- **Context:** Paths, the voice device, the ffmpeg binary and fonts were hardcoded for one Mac. Pixabay's key was read from `.env` relative to the current folder.
- **Decision:**
  - `settings.load()` builds a frozen `Settings` from `GILDED_ECHO_*` variables. Its defaults reproduce the Mac setup exactly.
  - Secrets are read by `settings.secret(name)` (environment first, then the project's `.env`) and never stored on `Settings`, so settings can be logged.
  - Bad values raise `ConfigError` naming the variable.
- **Consequences:**
  - The same code runs on a Linux worker by setting variables.
  - Per-tenant configuration will layer on top from the database (ADR-006).

## ADR-005: Local-first execution; the founder's Mac is the first worker

- **Status:** Accepted.
- **Context:** The M4 Pro produces about 300 twenty-minute documentaries a month at 50% use (derived from measurements). Cloud compute costs money with no revenue yet.
- **Decision:**
  - Run all production, including the private beta, on the Mac.
  - Design every component so it can move to a cloud worker unchanged: settings, preflight, relative storage keys, stateless jobs.
  - The Mac only makes outbound connections. Never expose the laptop to inbound internet traffic.
- **Consequences:**
  - Zero infrastructure cost until paying customers.
  - Availability depends on one laptop, so backups and resumable job state are mandatory.

## ADR-006: Durable state in SQLite first, Postgres when multi-node

- **Status:** Proposed (beta).
- **Context:** State today is implicit in folders. Customers need status, retries, quotas and usage records.
- **Decision:**
  - SQLite (WAL mode) for tenants, productions, stage runs, jobs, artifacts and usage events.
  - Move to Postgres only when more than one machine must lease jobs concurrently.
- **Consequences:**
  - No server to run during beta.
  - The schema must avoid SQLite-only features so the move is mechanical.

## ADR-007: Storage behind a port; relative keys; retention rules

- **Status:** Proposed (beta: local adapter; paid launch: S3-compatible adapter).
- **Context:**
  - A production holds 2.3 GB of deliverables and up to 13.3 GB of working files.
  - Paths are absolute today.
  - Delivery to customers will need signed links.
- **Decision:**
  - A `Storage` protocol (get, put (atomic), exists, size, list, delete, url).
  - Keys are relative to tenant and production.
  - Retention per artifact kind: deliverables for the plan's period, the render cache pruned after delivery, source media per provider terms.
- **Consequences:** Requires the TD-06 migration. Storage provider choice is deferred to when it is needed, and made on storage and egress price.

## ADR-008: Providers behind ports; one licence policy

- **Status:** Proposed. The licence-policy unification is started (implemented for the authoring helper).
- **Context:**
  - Commons and Pixabay logic lives in `studio.py` and the legacy `cinematic_v2.py`, with module-global search state.
  - Four licence filters disagreed: the authoring helper listed NC/ND files as usable.
- **Decision:**
  - Ports for TTS, AssetProvider, LLM, Vision and Encoder.
  - Each asset adapter returns a normalised asset (licence, attribution, source, page ID).
  - One `licences` module decides admissibility everywhere: picks, thumbnails, uploads.
  - Rate limiting and caching per provider instance.
- **Consequences:**
  - New providers (Openverse, Library of Congress, NARA, the Met, AIC) can be added without touching stages.
  - Licence behaviour is tested in one table.

## ADR-009: `ProductionError` instead of `SystemExit` in library code

- **Status:** Implemented.
- **Context:** Library functions raised `SystemExit`, which bypasses `except Exception` and would kill a worker loop.
- **Decision:**
  - `errors.ProductionError` (a `RuntimeError`) means "this input can't produce a correct output". It is not retried.
  - The CLI turns it into `"<step> stopped: <reason>"` and exit code 1.
  - Any other exception is an infrastructure failure, retried by the job runner.
- **Consequences:** Clear retry semantics. One test updated.

## ADR-010: Preflight checks and fail-fast before expensive steps

- **Status:** Implemented.
- **Context:** The plain Homebrew ffmpeg lacks the `subtitles` filter. Before this change, a missing filter failed the final mux after about an hour of rendering.
- **Decision:**
  - `doctor.py` checks Python, ffmpeg/ffprobe, the 24 filters and 2 encoders the pipeline uses, fonts, the voice package, the Pixabay key (presence only), disk, memory, the output folder and optional Ollama.
  - `render` and `shorts` call `require_ffmpeg()` first.
  - Workers will run the doctor at start-up.
- **Consequences:** Misconfiguration costs seconds, not hours.

## ADR-011: Measure before pricing; never invent prices

- **Status:** Implemented (measurement); pricing pending.
- **Context:** Plan prices are hypotheses, and costs were unknown.
- **Decision:**
  - `studio.py <script> usage` reports machine time per step and storage per part, from the production's own log and files.
  - Money appears only when unit prices are configured.
  - The production log records machine and worker count.
  - Pricing decisions cite usage reports.
- **Consequences:**
  - Prices will rest on evidence.
  - Authoring (LLM) cost still needs its own measurement.

## ADR-012: Openly licensed fonts for any non-Mac worker

- **Status:** Accepted. Resolver implemented; font choice pending (design decision).
- **Context:** The brand look uses Avenir Next, Optima, Baskerville, Arial and Impact, which are Apple or Microsoft system fonts licensed for use on their platforms.
- **Decision:**
  - Logical font names (`settings.FONTS`).
  - `GILDED_ECHO_FONT_DIR` supplies `<name>.ttf/.otf/.ttc` replacements.
  - Worker images ship only OFL or similarly licensed fonts.
  - System fonts are never copied off a Mac.
- **Consequences:**
  - Cloud output will look slightly different until an OFL set is chosen and the Mac switches to it too.
  - `graphics.VERSION` must be bumped when the Mac's fonts change, because cached clips depend on it.

## ADR-013: Authoring strategy for customers

- **Status:** Proposed (decide in Phase 0 after the token-cost measurement).
- **Context:**
  - Nokia's quality came from research, fact-checking and exact visual selection done in an interactive frontier-model session.
  - The local models (`qwen3:8b`, `gemma3:4b`, `qwen2.5vl:3b`) are not adequate for that.
  - A personal coding-assistant subscription is not a back end for a paid service.
- **Options:**
  1. **Assisted authoring.** The customer writes or edits the script in a guided editor. The studio validates it, finds exactly licensed visuals, and produces the video. Cheapest; quality depends on the customer.
  2. **Bring your own key.** Automated authoring runs on a hosted LLM using the customer's API key. No token cost to us; more friction.
  3. **Bundled authoring.** Our key, metered per production. Best experience, but the token cost is unknown, possibly dominant on low tiers.
- **Proposed decision:**
  - Beta with options 1 and 2, keeping human review mandatory (the QA gate already requires it).
  - Measure tokens for automated authoring on three topics.
  - Offer option 3 only on plans whose price covers the measured cost.
- **Consequences:** The product promise must say who authors. Marketing must not imply push-button documentaries.

## ADR-014: Measured encoder selection and two-generation deliverables

- **Status:** Accepted, 10 December 2026; supersedes the proposed libx264-only final export policy.
- **Context:** Unbounded x264 workers caused CPU oversubscription. Three lossy generations were unnecessary. Hardware quality, bitrate and cost must be measured separately.
- **Decision:** BALANCED defaults to one render job, four drawing/encoder/filter threads, professional 1080p. Use probed VideoToolbox on Apple Silicon or NVENC on compatible workers, with bounded software fallback. Burn subtitles during chapter composition, then stream-copy final picture. Keep clean chapters for Shorts and QA. Export quality and software encoding remain configurable.
- **Evidence:** The fresh 20.4-second production comparison and real AI/cache verification are recorded in [performance_report.md](performance_report.md) and [performance_report.json](performance_report.json). Earlier two-chapter observations remain under `output/benchmarks/nokia-ch0-1`; they are historical measurements, not a current full-production result.
- **Tradeoff:** Hardware HEVC preserved similar measured average VMAF on this sample at a larger file size. It is not claimed to match software at identical bitrate. Check representative footage and storage/egress costs before cloud procurement. No NVIDIA performance claims are made without a GPU benchmark.
- **Consequences:** Existing shots and chapters remain resumable; cache signatures distinguish encoders/quality. Final exports and clean concatenations are also cached. Automated checks do not replace editorial review. See [PERFORMANCE.md](PERFORMANCE.md) for commands and limitations.

## ADR-015: Quarantine legacy code instead of deleting it

- **Status:** Proposed (after TD-01).
- **Context:** About 3,750 lines are unreachable from the live pipeline. The project has no version history, so deleting them now would be irreversible.
- **Decision:**
  - After the project is under version control, move unreachable modules and their tests to `legacy/`, excluded from the test path.
  - Delete them in a later commit once nothing needs them. Git keeps them recoverable.
- **Consequences:** A clean live codebase with no irreversible loss.

## ADR-016: Preventive financial reservations and evidence-based costs

- **Status:** Accepted, 10 December 2026, for the single-host production engine.
- **Context:** The proposed $9.99 plan must fund full allowances. No verified standard-package cloud cost exists, and billing alerts do not bound concurrent spending.
- **Decision:** Use one transactional SQLite authority for jobs, per-operation reservations, resource/token/API quotas, reconciliation, pricing snapshots, administrative controls and audit records. Default prices remain unconfigured. Paid operations without prices and cloud operations without required quotes fail closed. Failed paid requests keep uncertain exposure until evidence-backed reconciliation. Production stages use preventive time/concurrency admission and live kill/deadline checks.
- **Reporting:** Provider-reported charges, estimates, local resources, projected cloud costs, variable expenses and fixed expenses remain separate. Reports expose incomplete coverage. Neither the $1 package cost nor a 70% contribution margin is claimed as achieved.
- **Deployment:** Workers on one host share one database. A multi-host SaaS requires a central authenticated reservation authority or PostgreSQL transactions with equivalent concurrency tests before deployment; separate worker ledgers are prohibited.
- **Details:** [COST_ENGINEERING.md](COST_ENGINEERING.md) contains commands, provider adapter contracts, limits, billing minimums and the next-documentary benchmark procedure.

## ADR-017: Isolated stage workers and a tenant-scoped durable control plane

- **Status:** Accepted, 10 December 2026, for single-authority execution.
- **Decision:** Keep the existing CLI engine, execute each stage in an isolated subprocess, and put authentication/entitlements, projects, durable jobs, progress and artifact authorization in a separate control layer. Use registered provider/execution ports and relative checksum-verified artifacts. Supply local/S3 storage and non-root CPU containers without provisioning paid infrastructure.
- **Recovery:** Lease expiry is evidence of lost contact, not proof work stopped. Fence state writes, preserve artifacts and financial exposure, and require reconciliation before ambiguous paid work is resumed. Completed stages do not rerun; uncertain checkpoint transfers are not blindly duplicated.
- **Deployment:** One SQLite/PID authority for local development or an initial single-host cloud execution. A multi-host fleet requires central transactional control/financial adapters and confirmed remote worker shutdown. GPU batch templates remain suspended and require a validated model/runtime/licence/price configuration.
- **Validation:** Native macOS, ARM64 Docker and emulated Linux x86-64 rendered the same six-second synthetic input successfully. This does not establish cloud throughput, full narration parity or commercial package cost.
- **Details:** [CLOUD_ARCHITECTURE.md](CLOUD_ARCHITECTURE.md) and [WORKER_LIFECYCLE.md](WORKER_LIFECYCLE.md).

## ADR-018: Workspace authorization and transactional customer credit reservations

- **Status:** Accepted, 11 December 2026, for local single-authority development.
- **Decision:** Keep organization/tenant identity in trusted principals, require workspace membership as well as scopes at the service layer, and inherit workspace/requesting-user identity into jobs. Store configurable plan snapshots and append-only expiring credit lots/entries beside job admission. Reserve allowance and create the job in one transaction; complete approved output accounting and release unused holds in the same completion transaction.
- **Accounting:** Customer seconds/premium credits are separate from provider USD exposure. Track generated content versions and approved latest output durations. Pauses/retries retain reservations; ambiguous premium submissions retain receipts/debits. Bounded, original-debit-linked restorations and platform grants require an audit trail.
- **Security:** Validate private upload snapshots in bounded parser subprocesses. Guard worker media networking against private-address redirects/DNS rebinding and disable untrusted media network protocols in managed FFmpeg inputs. Retrieved text/images are untrusted evidence and cannot authorize code, credentials or billing changes.
- **Billing:** Only a local sandbox provider/inbox exists; canonical identity/version reconciliation and atomic effect acknowledgements are tested. No live checkout or provider account is enabled. Nigerian founder eligibility is documented from primary provider sources before any selection.
- **Limits:** No full login/dashboard, distributed credit database, live payment adapter or claim of exhaustive malicious-media/model safety. See [MULTI_TENANT_ARCHITECTURE.md](MULTI_TENANT_ARCHITECTURE.md), [SUBSCRIPTION_AND_USAGE_MODEL.md](SUBSCRIPTION_AND_USAGE_MODEL.md), [SECURITY_THREAT_MODEL.md](SECURITY_THREAT_MODEL.md) and [BILLING_INTEGRATION_PLAN.md](BILLING_INTEGRATION_PLAN.md).

## ADR-019: Rights evidence is a production and delivery boundary

- **Status:** Implemented, 11 December 2026.
- **Decision:** Keep dated provider permissions, checksum-bound asset/model/voice provenance, scoped expiring reviews and machine/human compliance packages. Unknown/prohibited grants remain blocked; render success is not legal clearance. Customer delivery and final production approval revalidate current policy/registry, media and supporting report hashes.
- **Details:** [COMMERCIAL_LICENSE_AUDIT.md](COMMERCIAL_LICENSE_AUDIT.md), [CONTENT_PROVENANCE_POLICY.md](CONTENT_PROVENANCE_POLICY.md), [THIRD_PARTY_PROVIDER_REGISTRY.md](THIRD_PARTY_PROVIDER_REGISTRY.md).

## ADR-020: One master, local content inventory and explicit publishing approval

- **Status:** Implemented, 11 December 2026, with live adapters deferred.
- **Decision:** Reuse master video/captions across destination packages; index documentary/Short relationships under the existing tenant/workspace authority. Separate editorial approval, calendar reservation, destination approval, upload acceptance and verified publication. Use configurable IANA-zone schedules and atomic reservations, retaining excess generation in backlog.
- **Consequences:** No extra AI/voice/media generation for destination metadata. Unknown upload outcomes require reconciliation. OAuth/official API/analytics ports exist with no live integration or fabricated metrics. The example 25 Shorts/week exceeds the 14 YouTube candidate slots.
- **Details:** [CONTENT_MANAGEMENT.md](CONTENT_MANAGEMENT.md), [channel profiles](../config/channel_profiles.v1.json).

## ADR-021: Original animated cartoon scenes stand in for human footage

- **Status:** Implemented, 16 December 2026.
- **Context:** Licensed footage of real people at historical business events almost never exists under PD/CC0/CC BY. The earlier Blockbuster cut relied on text cards and empty-store photographs, which hurt human storytelling and pacing.
- **Decision:** Add a `scene` graphic type (`scenes.py`) that draws original, procedurally animated cartoon people (they blink, breathe, talk, gesture, walk and raise hands) in reusable presets: `meeting`, `store`, `counter`, `couch`, `mail`, `boardroom`. It is pure Pillow, so it needs no model, no network and no new dependency.
- **Rules:** Generic figures never carry a real person's name or likeness; labels name groups or roles. Every frame shows an on-screen "ILLUSTRATION" tag, and the script's disclosure states that the scenes are illustrations. Scenes illustrate documented events. They are never evidence, and they never invent a setting the sources do not support.
- **Consequences:** Rendering a scene costs about 0.14–0.34 s per 1080p frame on the M4 Pro (CPU). Scene clips are cached like other graphics. Presets are topic-independent; new presets are added to `scenes.PRESETS`. The tests are in `tests/test_cartoon_scenes.py`.

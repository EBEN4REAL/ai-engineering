# Commercial readiness audit

Date: 10 December 2026. Audited code: the `gilded-echo-studio` folder as it stands after *The Rise and Fall of Nokia* (the first documentary produced end to end).
Machine used for every measurement: MacBook Pro, Apple M4 Pro, 14 CPU cores, 24 GB unified memory.

Companion documents:

- [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md): where the code should go.
- [COMMERCIALIZATION_ROADMAP.md](COMMERCIALIZATION_ROADMAP.md): in what order, and what each stage costs.
- [TECHNICAL_DEBT.md](TECHNICAL_DEBT.md): the itemised register.
- [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md): the decision records.

## 1. Verdict

**The software is a strong single-operator production tool. It is not yet a product that a customer could use.**

What is commercially valuable already:

- **Deterministic, resumable production.** Every expensive output is named by a digest of its inputs, so re-runs redo only what changed. That is the right basis for idempotent cloud workers.
- **Compliance built in.** It has a licence allowlist, an attribution manifest per asset, a research manifest with claim statuses, and a QA publish gate that inspects real frames (subtitles, black bars, blank frames, duplicates, picture/sound sync, loudness). Competing "AI video" tools mostly skip this.
- **Original, free components.** Narration (Kokoro), music (procedural `score.py`) and animated data graphics (`graphics.py`) are produced locally and are free.
- **Low compute cost per minute, measured.** About 70 minutes of one M4 Pro produce a finished 20-minute 1080p documentary with five Shorts. No GPU is required.

What blocks selling it, ranked by impact:

1. **The quality comes from authoring that is not in the software.** Nokia's research, fact-checking, script, exact choice of 84 licensed images and clips, and frame-by-frame review were done in a long interactive AI-agent session. The software turns a finished `scripts/<slug>.json` into a video; it does not produce that script. A customer gets Nokia quality only if something writes a Nokia-quality script for them. That is either a costed hosted LLM (cost not yet measured) or a human-in-the-loop editor. See §5.4 and ADR-013.
2. **There is no product surface.** The software is a command-line tool run by one person. There are no accounts, job queue, API, web interface, billing, quotas, delivery or storage service.
3. **The code assumes one tenant.**
   - One Pixabay key and one Wikimedia contact.
   - One brand hardcoded as defaults: the Gilded Echo kicker, CTA text, voice and user agent.
   - Search state is held in mutable module globals that change per production (`cinematic_v2.TOPIC_TERMS`, `TOPIC_VARIANTS`).
   - Cached files are recorded by absolute path.
4. **Licences of the software stack were never checked for a hosted service.** Content licences, by contrast, are well handled. Open items:
   - Apple system fonts and Microsoft's Impact are used in every frame and thumbnail.
   - The ffmpeg build is GPLv3, with x264 inside.
   - `phonemizer-fork` is GPL.
   - H.264 patent licensing applies to an encoding service.
   - Pixabay's and Wikimedia's API terms for a multi-user service have not been checked.
5. **Unit economics are measured in time, not money.** Pricing ($9.99–$99.99) cannot be validated until the machine-hour, storage and LLM prices of a concrete offer are entered. The measurement tool now exists (`studio.py <script> usage`).
6. **The project has no version control.** The folder is untracked inside the parent `ai-engineering` repository, so there is no history and no way to roll back. This is the cheapest fix with the largest risk reduction.

## 2. Method

- I read every live module and traced which modules the production entry points actually import: `studio.py`, `qa.py`, `score.py`, the thumbnail tools and `fetch_series.py`.
- I measured instead of estimating:
  - step times from `production_log.json`;
  - storage per production on disk;
  - voice speed with a 15-beat Kokoro benchmark on MPS and on CPU;
  - per-shot render cost by rendering one image shot and one animated graphic in isolation;
  - a module-reachability analysis with Python's `ast`.
- I checked four separate licence filters against the same 12 licence strings.
- I ran the test suite before (86 passed) and after (138 passed) the changes.
- Verification on the real production: the refactored render plan finds 0 shots to re-render and matches all 9 assembled-chapter keys of the finished Nokia render. The kit reproduces byte-identical `description.txt`, `youtube_upload.md` and `attribution.csv`. QA still reports READY FOR HUMAN REVIEW, 86/100, 0 blockers.

**Not verified:**

- Cloud prices.
- Third-party terms of service.
- Legal questions (fonts, GPL, H.264).
- Customer demand.
- A cold, from-scratch production timed in one run. Steps were timed across separate runs, some partly cached.

## 3. Current architecture

```
scripts/<slug>.json  (hand/agent-authored: narration beats, exact visuals, graphics, research, packaging, Shorts)
        │
        ▼
studio.py <script> <step>          one process, one production, synchronous CLI
  voice ──► beats/*.wav, timeline.json, narration.wav, captions.srt         Kokoro TTS (local, MPS/CPU)
  score ──► score.wav                                                      score.py (procedural, original)
  visuals ► visuals/picks.json, visuals/assets/*                           Wikimedia Commons, Pixabay; search
                                                                            fallback via cinematic_v2 + Ollama vision
  review ─► review/*.jpg contact sheets
  render ─► render/shot_*.mp4 ─► chapter_*.mp4 ─► visuals.mp4 ─► <slug>.mp4 ffmpeg (libx264) + Pillow frames,
                                                                            ProcessPoolExecutor
  kit ────► youtube_upload.md, description.txt, attribution.*, research_manifest.json, fact_check.md, …
  shorts ─► shorts/*.mp4 (+ .srt, covers, upload kit)
  qa ─────► qa/qa_report.md, contact sheets, publish gate
  usage ──► usage_report.md/.json       (new)          prune ─► stale render clips (new)
        │
        ▼
output/productions/<slug>/   local disk; every stage's state is files; caches keyed by content digests
```

Strengths of this shape:

- Each step reads files and writes files, which makes it naturally resumable.
- `plan_render` (extracted in this pass) shows that rendering is already a set of independent jobs, which is exactly the unit a worker pool needs.

Weaknesses:

- Everything lives in one 1,584-line module (`studio.py`) that mixes ten responsibilities: domain model, TTS, providers, image processing, rendering, packaging, Shorts, QA glue, storage bookkeeping and the command line.
- State is implicit in the folder layout, with no database record of what ran, for whom, at what cost or with what outcome.

### Module inventory

| Kind | Modules | Lines |
|---|---|---:|
| Live pipeline | `studio.py` 1,584, `graphics.py` 818, `src/image_retriever.py` 501, `cinematic_v2.py` 466 (download, search fallback and key loading still live; its own renderer is not), `qa.py` 463, `score.py` 278, `src/visual_quality.py` 210, `manifests.py` 173, `make_short_thumbnail.py` 134, `make_thumbnail.py` 114, `fetch_series.py` 77 | ≈4,800 |
| Added in this pass | `settings.py` 168, `doctor.py` 191, `usage.py` 173, `errors.py` 7 | 539 |
| Authoring helpers (used by hand) | `commons_search.py`, `pixabay_search.py` | 112 |
| **Legacy, unreachable from the live pipeline** | `main.py`, `generate.py`, `produce.py`, `finalize.py`, `cinematic_preview.py`, `cinematic_upgrade.py`, `draft_preview.py`, `audit_visuals.py`, and 16 modules in `src/` (`production_engine`, `documentary`, `scene_renderer`, `shot_renderer`, `video_generator`, `image_composer`, `post_production`, `subtitles` (Whisper), `voiceover`, `script_generator`, `storyboard*`, `llm`, `prompts`, `models`, `generation_models`) | ≈3,750 |
| Tests | 138 tests in 5 files, 4–6 s; 15 test functions (3 files) exercise legacy modules only | |

## 4. Measured performance and resource use

From the Nokia production: 19.9 minutes, 124 narration beats, 130 shots plus 8 chapter cards. The shots are 41 video clips, 49 original graphics and 40 stills.

| Stage | Measured | Notes |
|---|---:|---|
| Voice (Kokoro) | 7 s model load; real-time factor 0.118 on MPS, 0.147 on CPU | ≈2.4 min (MPS) / 2.9 min (CPU) per 20 min of narration. Not a cost driver; no GPU needed. |
| Visuals (curated exact files) | 90 s | With warm API caches; a cold run was not logged. |
| Render | **61 min 29 s** (full re-render of all 138 clips, 5 workers) | ≈3.1 s of machine time per second of output. |
| One image shot, Ken Burns, isolated | 1.80 s per output second | Pillow frames piped to libx264 `medium`, CRF 17 |
| One animated graphic, isolated | 2.14 s per output second | Pillow drawing + libx264 |
| Shorts (5) | 3 min 27 s | |
| QA | 1 min 48 s (≈8 cores busy) | Samples 130 frames twice (subtitled and clean) |
| **Total logged (longest run of each step)** | **68 min 13 s** + voice ≈2.5 min | 205 s of machine time per finished minute |

Storage of one production (from `usage_report.md`):

| Part | Size |
|---|---:|
| Deliverables (final video 2.0 GB, Shorts, captions, kit) | 2.31 GB |
| Render cache | 12.22 GB, of which **4.31 GB is stale** (earlier versions of edited shots) |
| Source media (downloads, graphic posters) | 0.72 GB |
| Narration and music | 0.34 GB |
| **Total** | **15.6 GB** |

Earlier in this project I estimated the stale cache at about 12 GB. The new measurement shows that was wrong. The other 7.9 GB of the render cache are current clips, and they are what make a one-shot fix re-render in minutes rather than an hour.

### Where the render time goes

Every frame is H.264-encoded **three times**, each time at preset `medium` and CRF 17–18:

1. as a shot clip;
2. again when each chapter's crossfades are assembled;
3. a third time when subtitles are burned in.

Shot frames are drawn in Python (Pillow resizes per frame). Up to 5 worker processes each run an x264 encoder that sizes its own thread count, so the 14 cores are oversubscribed and nobody tunes it.

These are the main optimisation levers (TD-09, ADR-014). Any change must be measured against the current output quality.

## 5. Findings by area

Severity: **C** = blocks commercial use, **H** = fix before private beta, **M** = before paid launch, **L** = when convenient.

### 5.1 Architecture and coupling

| Sev | Finding | Evidence |
|---|---|---|
| H | One module, ten responsibilities; most functions take `(script, root)` and reach into files directly. | `studio.py` |
| H | The live visuals step depends on a legacy module. It calls `cinematic_v2.download`, `materialize`, `get_json` and `pick`, and the Pixabay key loader, and it **mutates that module's globals** per production. That is unsafe as soon as two productions share a process. | `studio.step_visuals` |
| M | Constructing the Commons retriever also builds an Ollama vision evaluator, even when only metadata lookups are needed. | `src/image_retriever.py` `__init__` |
| M | Production state is implicit in files. Nothing records who asked for a production, its status, or its cost. | output layout |
| L | Library code raised `SystemExit`, which bypasses `except Exception` in any worker. **Fixed:** it now raises `errors.ProductionError`. | 8 sites |

### 5.2 Production pipeline

- **Strong points:**
  - Resumability is content-addressed: beats by text + voice + speed, picks by visual spec, clips by spec + length + motion, chapters by clip list.
  - Unfinished renders write `.part` files.
  - Lengths are verified at clip, chapter and final level. This was added after a real 59 s picture/sound desync.
- **H:** there is no job abstraction, no retry policy beyond HTTP retries, and no time or disk budget per production.
- **M:** stage ordering and dependencies are known only to `main()` and its users. `all` runs a fixed list.

### 5.3 AI model integrations

| Model | Where | Status | Licence |
|---|---|---|---|
| Kokoro-82M TTS | `studio.step_voice`, `short_cta_voice` | Live | Package metadata says Apache-2.0. **Check** the model card for the weights and voices before commercial use. |
| `gemma3:4b` via Ollama (vision scoring) | Search fallback only (`cinematic_v2.pick` → `src/visual_quality.py`) | Live but rarely used: curated scripts bypass it | Gemma terms: **review** before commercial use |
| `qwen3:8b` via Ollama (scripts) | `src/script_generator.py` | Legacy, unused | Not checked |
| faster-whisper | `src/subtitles.py` | Legacy, unused | Not checked |
| ACE-Step 1.5 (music) | `tools/` clone, 33 MB | Not used by the live pipeline | MIT |

Ollama is reached at the fixed address `127.0.0.1:11434`, and the model names are hardcoded. There is no provider abstraction for TTS, LLM or vision.

### 5.4 Authoring: the commercial gap

The live software has no automated research or script stage. The legacy `script_generator.py` (local `qwen3:8b`) was abandoned because its quality was not good enough.

The installed local models (`qwen3:8b`, `gemma3:4b`, `qwen2.5vl:3b`) are not capable of the research, source verification and exact visual selection that Nokia needed. That is a judgement from what Nokia required, not a benchmark.

A frontier model reached through an interactive coding-assistant subscription cannot legitimately serve as the back end of a paid service. A hosted service needs a commercial API priced per token.

Options are compared in ADR-013 and the roadmap. The recommendation for the beta: the customer supplies or edits the script with assistance, or brings their own LLM API key. Meanwhile, measure the token cost of automated authoring before bundling it into any plan.

### 5.5 External APIs

- **Wikimedia Commons:**
  - It has an exact-title lookup, batched page-id backfill (50 per request), backoff on HTTP 429, and a contact in the User-Agent.
  - **H:** there is a single operator contact and no request-rate limiter beyond retries. A multi-tenant service needs one identified, rate-limited client per instance and must follow Wikimedia's User-Agent and API etiquette.
- **Pixabay:**
  - It does exact-ID lookups, caches responses for 24 h on disk, keeps the key out of cache files and logs, and downloads media to local storage.
  - **C (legal):** check Pixabay's API terms for a service used by many customers, including rate limits, caching and attribution or linking requirements.
- **Openverse:** only in the search fallback.
- **Search-response cache:** files in `visuals/api_cache`, a 24 h TTL by file age, no size bound.

### 5.6 FFmpeg

- **Invocations:**
  - per-shot encoding (Pillow → rawvideo pipe → libx264);
  - stock-video looping and trimming;
  - chapter assembly with `xfade`;
  - concat;
  - the final mux with `subtitles` (libass), sidechain-ducked music and `loudnorm` to −14 LUFS;
  - the Shorts with `subtitles`/ASS and overlays;
  - QA probes, frame grabs and `ebur128`;
  - poster extraction.
- **Fixed in this pass:**
  - Every call now uses the binary from `settings.py`, which prefers Homebrew's `ffmpeg-full` automatically. The plain Homebrew `ffmpeg` on PATH lacks the `subtitles` filter, which used to make a render fail at the final mux after an hour of work.
  - `render` and `shorts` now check the 24 filters and 2 encoders they need before starting (`doctor.require_ffmpeg`).
- **Licence:** the build is `--enable-gpl --enable-version3`, without `nonfree`. Running it on our own servers is not distribution. Shipping it in a desktop installer would be. H.264 encoding is subject to patent-pool licensing questions for a commercial service. **Ask for a legal opinion before paid launch.**

### 5.7 Visual retrieval

- **Curated mode, used for Nokia:** exact Commons titles or Pixabay IDs, licence-checked at pick time, cropped from the full-resolution download, with reuse refused unless marked deliberate.
- **Search fallback:**
  - query variants and metadata filters;
  - at most 16 vision-model evaluations per shot;
  - a topic regex. Its default is Roman-history-specific (`TOPIC_TERMS`, `TOPIC_VARIANTS`, `CURATED` in `cinematic_v2.py`) and must be overridden per script.
- **H:** the licence policy existed in four places that disagreed:

  | Licence | Commons retriever (production gate) | `manifests.licence_status` (attribution) | `commons_search.py` (authoring helper) |
  |---|---|---|---|
  | CC BY-NC 2.0 | rejected | review | **listed as usable** |
  | CC BY-ND 2.0 | rejected | review | **listed as usable** |
  | CC BY-NC-SA 3.0 | rejected | review | **listed as usable** |
  | PDM | rejected (but `commons_asset` adds it back) | ok | usable |

  No NC or ND file reached a video, because the production gate and the attribution manifest both rejected them. But the helper is where exact titles are chosen. **Fixed:** the helper now uses `manifests.licence_status`, with 13 new tests. The retriever and `studio.FREE_LICENSES` still keep their own lists (TD-07).
- **H:** thumbnails (`make_thumbnail.py`, `make_short_thumbnail.py`) take any local image, with **no licence gate and no attribution record**.

### 5.8 Narration and subtitles

- **Narration:** Kokoro's per-beat word timestamps drive the captions, graphic cues and cuts, which is precise and free.
- **Captions:** natural phrase breaks (a cost-based chunker). Long-form captions are burned in via libass with a `.srt` and `.vtt` alongside; Shorts get word-by-word ASS captions.
- **QA:** a frame-level check proves the captions are actually in the pixels.
- **Defaults:**
  - English only: language `b` (British English) and voice `bm_george` are the defaults.
  - The subtitle font is chosen by family name (`Arial`), resolved by the platform's font lookup, so output differs on Linux. It is now configurable (`GILDED_ECHO_SUBTITLE_FONT`).

### 5.9 Script / storyboard

- The script JSON is a rich, well-documented production contract. It covers beats, visuals, cuts, graphics, research claims, packaging and Shorts.
- **H:** there is no schema or version field, and nothing validates a script up front. Errors appear mid-step: a sync word that isn't spoken, an unknown graphic type, an unresolved title.
- **C, once customers submit scripts:** several fields become untrusted input:
  - file paths (`music`, `backdrop`/photo paths) can read arbitrary server files;
  - regexes (`topic_terms`) are a regex denial-of-service risk;
  - nothing bounds sizes or durations.

  A validated schema must sit in front of any customer-submitted script (TD-11).

### 5.10 Configuration

| Before this pass | After |
|---|---|
| Constants scattered; output root relative to the current directory; `.env` and music paths relative to the current directory; `device='mps'` hardcoded (fails on Linux or other non-Apple workers); macOS font paths in 6 files; ffmpeg taken from PATH | `settings.py`: one frozen `Settings` from environment variables with defaults that reproduce the Mac setup exactly. It covers the output root, ffmpeg/ffprobe, TTS device (`auto` → mps / cuda / cpu), worker count, a font replacement folder, the subtitle font, and optional unit prices. Secrets are read on demand by `settings.secret()` and never held on the settings object. Paths are anchored to the project. |

### 5.11 Storage management

- **Layout:** one folder per production, about 15.6 GB each. The render cache is 78% of that.
- **C for hosted use:**
  - `visuals/picks.json` stores **absolute** paths (all 130 Nokia picks contain the home-directory path).
  - Chapter-card cache keys include an absolute backdrop path.
  - So a production cannot be moved to another folder, machine or object store without invalidating caches (TD-06).
  - No deliverable leaks the path. I checked every `.json`, `.md`, `.csv` and `.txt` file that gets published.
- **Fixed:** `studio.py <script> prune` lists clips that no current shot uses and deletes them only with `--apply`. It never touches `.part` files, deliverables, narration or downloads. For Nokia: 173 files, 4.31 GB. **Nothing was deleted;** that is the user's decision.
- **Missing:** a retention policy (for example, drop the render cache N days after delivery), quotas, and an object-storage abstraction.

### 5.12 Dependency management

- `requirements.txt` was a full `pip freeze` that **omitted Pillow**, which almost every module imports. **Fixed:** pinned `pillow==13.0.0`, and added `requirements-dev.txt` with `pytest`.
- **H:** system dependencies are undeclared outside the docs:
  - `ffmpeg-full` with libass;
  - espeak-ng data, through `espeakng-loader`.

  Nothing pins the Python version (the venv runs 3.11.18). The freeze includes many transitive packages from legacy experiments (spaCy and others pulled in by `misaki`).
- **M:** there is no container definition, so a worker can't be reproduced off the Mac. Add one before cloud workers. It needs no paid infrastructure.

### 5.13 Error handling

- **Good:**
  - Unresolved shots are recorded, and production continues.
  - Downloads retry with backoff.
  - Each step's status and time go to `production_log.json`.
  - Length checks stop a bad render.
- **Fixed:**
  - `ProductionError` replaces `SystemExit` in library code.
  - The CLI reports `"<step> stopped: <reason>"`.
  - Configuration errors name the variable.
- **H:**
  - Logging is `print()` with no levels, no JSON and no production or job identifiers.
  - Some broad `except Exception` handlers swallow details: the visuals step prints the exception type and message only.

### 5.14 Testing

- 138 tests: the 86 from before plus 52 new ones covering settings, doctor, usage, render planning, prune and the licence-helper fix. They run in 4–6 s, offline, with mocked HTTP. One ffmpeg integration test runs when ffmpeg is available.
- **Gaps:**
  - no end-to-end test of `voice`, `render`, `shorts` or `kit` on a tiny production;
  - no CI;
  - no type checking;
  - 15 tests exercise dead legacy code.

### 5.15 Security

- **Good:**
  - The Pixabay key never reaches logs, cache files or reports.
  - `.env` is git-ignored.
  - Wikimedia gets the contact; other hosts don't.
  - Downloads are capped at 60 MB.
  - Media comes only from provider APIs, not from user-supplied URLs.
- **For a service (C before any customer input):**
  - validate script schemas and confine file paths;
  - bound regexes;
  - per-tenant isolation of working folders;
  - resource limits per job (time, disk, memory);
  - an allowlist of download hosts against SSRF, before user-supplied URLs or providers are ever added;
  - authentication and authorisation;
  - encrypted storage of customers' API keys;
  - an audit log;
  - checks on uploads (image decompression bombs: set Pillow's `MAX_IMAGE_PIXELS` policy explicitly).
- **L:** `text.py` (git-ignored personal notes) holds an SSH public key. It is not a secret, but it doesn't belong in a project folder.

### 5.16 Copyright and licensing

- **Content:** strong. Allowed licences are PD, CC0, PDM, CC BY and Pixabay. Per-asset attribution goes to JSON and CSV, CC BY credits are grouped in the description with permanent links, and crops are marked "(cropped)". QA blocks any unverified licence or claim.
- **Software and fonts:** not reviewed before. Items for a legal check before beta:

| Item | Risk | Action |
|---|---|---|
| Avenir Next, Optima, Baskerville, Arial (Apple system fonts) in every graphic, card and caption | Apple's licence covers use on Apple hardware; they must not be copied to Linux or cloud workers | Choose openly licensed (OFL) replacements for workers; `GILDED_ECHO_FONT_DIR` support added |
| Impact (Microsoft) in long-form thumbnails | Same | Same |
| ffmpeg (GPLv3 build with x264) | Fine on our own servers; distribution obligations apply if ever shipped to customers | Keep server-side; record in a licence inventory |
| H.264 encoding in a commercial service | Patent-pool licensing question | Legal opinion; consider AV1/VP9 for intermediates or delivery as options |
| `phonemizer-fork` (GPL), espeak-ng data | Server-side use is generally not distribution | Licence inventory; avoid shipping in client software |
| Kokoro weights and voices | Package says Apache-2.0 | Confirm on the model card |
| `assets/music/documentary.mp3` (YouTube Audio Library) | Licensed for YouTube use by the channel owner, **not** for a service that renders other people's videos | Never use it in customer productions; legacy scripts only |
| Pixabay API (content and API terms) | Multi-user use, caching, attribution or linking | Review the API terms |
| Customer-supplied media | Customers may upload unlicensed material | Terms of service, a takedown process, and licence attestation per upload |

### 5.17 Existing production outputs

Inventory: 23 GB in `output/productions`.

- **Nokia:** 15.6 GB, complete.
  - The 19.9 min video and 5 Shorts.
  - A full kit, an attribution manifest (84 assets) and a research manifest (46 claims).
  - QA: READY FOR HUMAN REVIEW, 86/100.
- **2008 financial crisis:** 8.3 GB, complete, published earlier.
- **studio-test:** 149 MB.

All were preserved. Nothing was deleted or re-rendered in this pass.

## 6. Hardcoded assumptions that prevent commercialization

| Assumption | Where | Status |
|---|---|---|
| Output folder relative to the current directory | `studio.main` | **Fixed** (`GILDED_ECHO_OUTPUT_ROOT`, project-anchored default) |
| Voice runs on Apple GPU (`device='mps'`) | `step_voice`, `short_cta_voice` | **Fixed** (`auto`) |
| ffmpeg-full must be first on PATH | everywhere | **Fixed** (auto-detect + doctor) |
| macOS system font files | `graphics`, `qa`, `studio`, thumbnail tools | **Configurable** (`GILDED_ECHO_FONT_DIR`); OFL font set still to choose |
| Absolute file paths in caches | `picks.json`, card cache keys | Open (TD-06) |
| One brand: "Gilded Echo" kicker, CTA text, graphic credit "Gilded Echo", user agent | `studio.py` | Open: needs a per-tenant brand kit |
| English, British voice | script defaults | Open: Kokoro supports other languages; captions and QA assume Latin script |
| 1920×1080 at 30 fps; Shorts 1080×1920 | constants | Acceptable for beta |
| History-documentary editorial rules (Roman topic regex, history CTAs) | `cinematic_v2`, script defaults | Open: becomes per-template configuration |
| One Pixabay key and one Wikimedia contact | `.env`, `--contact` | Open: per-instance clients with rate limiting |
| One production per process; module-global search state | `cinematic_v2` | Open (TD-04) |

## 7. Duplicated functionality

- **Two render pipelines:** `studio.py` (live) and `cinematic_v2.py` plus `src/production_engine.py`, `scene_renderer`, `shot_renderer`, `video_generator` and `post_production` (legacy).
- **Three subtitle implementations:** `studio.caption_cues` (live), `src/subtitles.py` (Whisper, legacy) and the `cinematic_v2` mux.
- **Four licence filters:** see §5.7. One is now unified.
- **Repeated small helpers:** `save_json`, `duration`/`video_seconds`, `run`/`ffmpeg`, defined in several modules each.

## 8. Changes made in this pass

All are backward compatible, covered by tests, and verified on the real Nokia production.

| Change | Why (finding) | Verification |
|---|---|---|
| `settings.py`: paths, tools, device, fonts, unit prices, secrets | §5.10, §6: the Mac-only assumptions block any second machine | 10 tests; Nokia kit byte-identical |
| ffmpeg auto-detection + `doctor.py` preflight; `render` and `shorts` fail fast | §5.6: a PATH mistake used to cost an hour | 8 tests; doctor flags the plain Homebrew build (`missing: subtitles`); QA run with plain ffmpeg on PATH still passes |
| `errors.ProductionError` replaces `SystemExit` | §5.1, §5.13: workers must be able to catch failures | Existing test updated |
| `plan_render` extracted from `step_render` | Rendering as independent jobs (worker model); enables prune and usage | Nokia: 0 pending jobs, 9/9 chapter keys match |
| `studio.py … prune [--apply]` | §5.11: 4.31 GB stale per production | 2 tests; dry run on Nokia, nothing deleted |
| `studio.py … usage` → `usage_report.md/.json`; the production log records machine and worker count | §1.5: pricing needs measured unit costs | 5 tests; Nokia report generated |
| `commons_search.py` uses the single licence policy | §5.7: the helper listed NC/ND files as usable | 13 tests |
| `pillow` pinned; `requirements-dev.txt` | §5.12 | Imports verified in the venv |

## 9. Open questions for the founder

1. **Version control.** Should `gilded-echo-studio` become its own Git repository, or be committed into the parent `ai-engineering` repository? I recommend its own repository. It is a product with its own history, licence inventory and future collaborators.
2. **Authoring model for customers (ADR-013).** The choice is between assisted editing, bring-your-own LLM key, or a bundled hosted LLM. It determines both pricing and the size of the beta.
3. **Fonts.** The brand look depends on Avenir Next, Optima and Baskerville. Choosing OFL replacements is a design decision for you, and is needed before any non-Mac worker.
4. **Pruning.** Should the 4.31 GB of stale Nokia render clips be deleted now (`prune --apply`)?

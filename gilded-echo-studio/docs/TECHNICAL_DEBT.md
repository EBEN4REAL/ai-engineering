# Technical debt register

Date: 10 December 2026. Each item has evidence, impact, a fix, an effort estimate (S < 1 day, M 1–3 days, L > 3 days, all part-time) and a target phase:

- **Now:** Phase 0.
- **Beta:** before the private beta.
- **Paid:** before the paid launch.
- **Later:** after paying customers.

The phases are defined in [COMMERCIALIZATION_ROADMAP.md](COMMERCIALIZATION_ROADMAP.md). Resolved items stay listed so the reasoning is kept.

## Open

| ID | Debt | Evidence | Impact | Fix | Effort | When |
|---|---|---|---|---|---|---|
| TD-01 | **No version control** | The folder is untracked (`?? ./`) in the parent `ai-engineering` repository | No history, no rollback, no review, no CI; any bad edit is permanent | Own Git repository (recommended) or commit into the parent; protect `.env`, `output/`, `assets/` with the existing `.gitignore` | S | Now |
| TD-02 | `studio.py` is a 1,584-line module with ten responsibilities | Domain, TTS, providers, image processing, render, kit, Shorts, QA glue, storage bookkeeping, CLI | Hard to test pieces, hard to put behind a worker or API, merge-conflict magnet | Extract stage by stage into `gilded_echo/` (TARGET_ARCHITECTURE §3, §10); keep `studio.py` as a thin CLI | L | Beta (gradually) |
| TD-03 | ≈3,750 lines of legacy code unreachable from the live pipeline; 15 tests exercise it; 9 render logs (≈1 MB) in the project root | Reachability analysis (audit §3) | Confuses newcomers and the agent; slows search; false sense of coverage | Move to `legacy/` with its tests after TD-01; delete later once nothing needs it | S | Now (after TD-01) |
| TD-04 | The live visuals step depends on legacy `cinematic_v2` (download, materialize, `get_json`, `pick`) and **mutates its module globals** (`TOPIC_TERMS`, `TOPIC_VARIANTS`) per production; the defaults are Roman-history-specific | `studio.step_visuals` | Two productions in one process interfere; topic leakage between tenants | `AssetProvider` adapters plus a per-production `SearchConfig` object; no module-level state | M | Beta |
| TD-05 | Constructing the Commons retriever also creates an Ollama vision client | `src/image_retriever.py` `__init__` | Hidden dependency on a local model server for a plain metadata lookup | Inject the evaluator lazily, only for search fallback | S | Beta |
| TD-06 | **Absolute paths** stored in `visuals/picks.json` (130/130 Nokia picks) and inside chapter-card cache keys (backdrop path) | `step_visuals`, `graphic_asset`, `plan_render` | A production can't move to another folder, machine or object store; moving it would silently invalidate caches and re-render the cards | Store paths relative to the production; resolve on read (accept old absolute paths); one-time migration that rewrites card keys to their relative form and renames the matching cached files, so nothing re-renders | M | Now |
| TD-07 | Licence policy duplicated: `manifests.licence_status`, `HistoricalImageRetriever.allowed_license`, `studio.FREE_LICENSES` (and formerly `commons_search.OK`) | Audit §5.7 table | Policies can drift apart; the helper had already drifted (NC/ND listed as usable) | One `domain/licences.py`; every gate calls it; one parametrized test table | S | Now |
| TD-08 | `print()` logging with no levels, structure or identifiers | 31 prints in `studio.py` | Can't debug other people's productions or build metrics | `logging` with a JSON formatter (`tenant_id`, `production_id`, `stage`, `job_id`), plus the human console | M | Beta |
| TD-09 | Every frame is H.264-encoded **three times** at `medium`, CRF 17–18 (shot → chapter → final); Python/Pillow draws every frame; 5 processes × auto-threaded x264 on 14 cores | Render 61.5 min = 87% of production time; 1.8–2.1 s of machine time per output second per shot | The dominant cost of every production | Measure, one change at a time, against the current output: (a) faster or lossless intermediates; (b) VideoToolbox for intermediates; (c) fold chapter assembly into the final pass; (d) workers × threads ≤ cores; (e) vectorised Ken Burns (ffmpeg `zoompan`/`crop` expressions). Ship only what keeps quality | M | Paid (measure in beta) |
| TD-10 | Render cache grows without a retention policy (12.2 GB per production; 4.3 GB stale for Nokia) | `usage_report.md` | Disk and future storage bills | `prune` exists (manual); add automatic pruning N days after delivery and a per-tenant storage quota | S | Beta |
| TD-11 | **No schema or validation for scripts.** Errors appear mid-step; path fields (`music`, backdrop and photo paths) and regexes (`topic_terms`) would be untrusted input from customers | Script contract lives only in the `studio.py` docstring | Wasted renders; path traversal and regex denial of service once customers submit scripts | Schema v1 (a JSON Schema document in the repo, or pydantic, which is already installed), `schema_version`, path confinement, regex length and timeout limits, range checks; validate before `voice` | M | Now |
| TD-12 | Default fonts are Apple system fonts; no openly licensed set chosen | `settings.FONTS` | Cloud or Linux workers can't legally use the current look | Choose OFL equivalents (a design decision); ship them in the worker image via `GILDED_ECHO_FONT_DIR` | S | Beta |
| TD-13 | Burned-in subtitle font picked by family name through libass's platform lookup | `step_render` style string | Different rendering on Linux | Ship the subtitle font file with `fontsdir` for libass; the setting already exists | S | Beta |
| TD-14 | One brand hardcoded as defaults: kicker "Gilded Echo", CTA text, graphic credit, user agents, voice `bm_george`, language `b` | `studio.py` | Every customer video would be Gilded Echo-branded | Brand kit per tenant; Gilded Echo is tenant #1 | M | Beta |
| TD-15 | One Pixabay key and one Wikimedia contact; HTTP retries but no request-rate limiter; search-response cache has no size bound | `cinematic_v2.get_json`, retriever session | Bans or throttling at multi-user volume; unbounded disk | A token-bucket limiter per provider instance; bounded cache with eviction; provider-terms review | M | Beta |
| TD-16 | No CI, no type checking, no lint | — | Regressions found late | CI (tests + `doctor` in a container); add type hints to the domain modules as they're extracted | S | Now |
| TD-17 | Dependencies: full `pip freeze` with legacy packages; system dependencies (ffmpeg-full with libass, espeak-ng data) declared only in docs; Python version unpinned (venv 3.11.18) | `requirements.txt` | Unreproducible workers | Split runtime/dev (started), add a container definition that installs ffmpeg and fonts, pin Python, prune unused packages after TD-03 | M | Beta |
| TD-18 | Thumbnails take any local image: no licence check, no attribution record | `make_thumbnail.py`, `make_short_thumbnail.py` | A thumbnail is the most visible asset and has the weakest licence control | Thumbnails take a pick or provider reference, not a path; record them in `attribution.json`; QA checks them | S | Now |
| TD-19 | No end-to-end test of `voice`, `render`, `shorts`, `kit` on a tiny production | Test inventory | Refactors of these steps are verified only by hand on real productions | One slow-marked integration test with a 3-beat script, synthetic images and a fake TTS | M | Beta |
| TD-20 | No per-job timing inside `render` (only per step) | `production_log.json` | Can't attribute cost to graphics vs stills vs video, or spot slow shots | Record seconds per render job (in `stage_run`/`job` rows once they exist) | S | Beta |
| TD-21 | `tools/ACE-Step-1.5` (33 MB clone) is not used by the live pipeline | Reachability | Clutter; a licence inventory item | Remove from the project tree or document its purpose | S | Later |
| TD-22 | The library had no catchable error type for failed steps | 8 `SystemExit` sites | Workers die instead of failing a job | **Resolved:** `errors.ProductionError` | — | Done |
| TD-23 | Pillow decompression-bomb limits are left at library defaults | Image loading in `fetch`, `crop_still`, graphics | Malicious uploads (once customers upload) | Set `Image.MAX_IMAGE_PIXELS` deliberately; reject oversized uploads before decoding | S | Beta |
| TD-24 | `pixabay_search.py` (authoring helper) still uses a macOS font path | 1 site | Helper won't run on Linux | Use `settings.font_file('ui_bold')` | S | Later |

## Resolved in this pass (10 December 2026)

| Was | Resolution | Verified by |
|---|---|---|
| Output root, `.env` and music paths relative to the current directory | `settings.py` anchors them to the project; `GILDED_ECHO_OUTPUT_ROOT` override | Tests; Nokia kit byte-identical |
| `device='mps'` hardcoded (fails off Apple hardware) | `GILDED_ECHO_TTS_DEVICE=auto` resolves to mps / cuda / cpu | Tests; CPU and MPS voice benchmarks run |
| ffmpeg-full had to be first on PATH; a missing `subtitles` filter failed at the final mux after an hour | Auto-detect ffmpeg-full; `doctor.py`; `render`/`shorts` preflight | Tests; QA run with only plain ffmpeg on PATH passes |
| macOS font paths in 6 files | `settings.FONTS` + `font_file()` with `GILDED_ECHO_FONT_DIR` replacements | Tests |
| `SystemExit` in library code | `ProductionError` (TD-22) | Tests |
| Render planning inseparable from rendering | `plan_render()` (pure; writes nothing) | Nokia: 0 pending jobs, 9/9 chapter keys match |
| No way to see or reclaim stale render clips | `studio.py … prune [--apply]` | Tests; Nokia dry run: 173 files, 4.31 GB |
| No cost measurement | `studio.py … usage`; machine and worker count in `production_log.json` | Tests; Nokia report |
| `commons_search.py` listed CC BY-NC/ND files as usable | Uses `manifests.licence_status` | 13 tests |
| Pillow missing from `requirements.txt`; no dev requirements | Pinned `pillow==13.0.0`; `requirements-dev.txt` | Import check |

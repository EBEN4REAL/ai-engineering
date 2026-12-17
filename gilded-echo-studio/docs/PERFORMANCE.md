# Production performance

Balanced is the default production profile. Exports remain 1920×1080 at 30 fps;
Shorts remain 1080×1920. Quality is independent of resource profiles.

## Commands

Run from the repository root with existing narration and chosen assets:

```bash
.venv/bin/python doctor.py
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile eco
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile balanced
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile performance
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json shorts --profile eco
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json all --profile balanced
```

| Profile | Simultaneous shot renders | Drawing / software encoder / filter threads per job | Chapter jobs |
|---|---:|---:|---:|
| ECO | 1 | 2 / 2 / 2 | 1 |
| BALANCED | 1 | 4 / 4 / 4 | 1 |
| PERFORMANCE on 14 cores / 24 GB | 3 | 3 / 3 / 3 | 2 |

PERFORMANCE sizes jobs to cores and physical RAM, with at most four jobs and
approximately 6 GB per job. It pauses new submissions while memory is low.
Thread counts are budgets for individual components, not a machine-wide CPU cap;
Pillow, FFmpeg, decoders and monitoring can overlap. ECO adds scheduling niceness.
No profile changes fan controls, thermal protections or unrelated applications.

Environment overrides propagate to worker processes:

```bash
GILDED_ECHO_PROFILE=eco .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render
GILDED_ECHO_THREADS=6 GILDED_ECHO_WORKERS=2 .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile performance
GILDED_ECHO_ENCODER=software .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render
GILDED_ECHO_FINAL_CODEC=h264 .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render
GILDED_ECHO_EXPORT_QUALITY=high .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render
GILDED_ECHO_EXPORT_QUALITY=draft .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render
```

`GILDED_ECHO_ENCODER=auto` probes the encoder with a real encode. Apple Silicon
uses VideoToolbox HEVC intermediates and HEVC or H.264 exports when both exact
configurations work. NVIDIA cloud workers can use NVENC when its probes succeed.
Otherwise encoding falls back to bounded libx264 on macOS or Linux. Explicit
`hardware` also falls back safely when unavailable. No NVIDIA or Linux GPU was
available for measurement here. Hardware decoding currently uses VideoToolbox;
software filters still run on CPU. An encoder probe cannot guarantee every source
is compatible; a failing source stops the job rather than committing a bad cache.

Professional software exports use x264 medium CRF 18; intermediates use CRF 17.
VideoToolbox uses quality 70, with high=75 and draft=50. NVENC uses VBR CQ 19
for professional final output. These are quality targets rather than bitrate caps.
Hardware exports can consume more storage and bandwidth, which may offset cloud
compute savings. Compare codecs and quality on representative footage before
choosing a worker or storage tier.

## What avoids work

Shots are content-addressed and reused after duration validation. Chapter keys
include clip identities, transitions, encoder settings, captions and subtitle style.
Changing captions rebuilds subtitled chapters while retaining clean chapters and
shots. Clean and subtitled chapters share decoded/filter frames; final assembly
copies the subtitled video stream and encodes the mixed audio. This reduces the
deliverable from three lossy generations to two. The subtitle-free copy is retained
for Shorts and pixel-based QA, so total encoded media seconds need not fall even
when the deliverable loses a generation.

Frame drawing has a bounded queue of twice the drawing thread count. Animation
stays deterministic. Crossfades and subtitle burn-in remain software filters;
removing them or replacing Pillow drawing without quality validation would change
the production's appearance. Stock clips are trimmed/looped directly. Narration,
score, downloaded assets, provider responses and rendered segments are reused.
Stream copying applies only after normalization to matching chapter formats.
Arbitrary downloaded clips cannot safely be concatenated by stream copy.

Vision assessments persist under `output/cache/vision`, keyed by image content,
model, prompt version and narration/query. Deterministic resolution/flat-image
checks and metadata filtering run before inference. Near-duplicate candidate
images reuse assessments within the same context. Search is bounded by
`GILDED_ECHO_MAX_VISION_EVALS` (16 by default). Curated selections skip vision.
Provider search requests run in parallel; vision inference is serialized with a
cross-process filesystem gate to protect unified memory. Image batching is
intentionally one candidate per call to preserve the assessment schema and avoid
large image-context allocations. TTS processes narration in cached beats.

Structured text responses also persist, validated against their requested schema.
`GILDED_ECHO_TEXT_MODEL` selects the local text model; `GILDED_ECHO_VISION_MODEL`
selects vision; `GILDED_ECHO_OLLAMA_HOST` selects the server. Text calls request
unloading after their response; vision is unloaded at stage exit, including failure.
Repeated cached narration no longer loads Kokoro. There is no production hosted-AI
adapter to optimize in this repository; future providers must include provider,
model revision, parameters and schema in their cache identity.

## Cancellation and resume

Ctrl-C or SIGTERM unwinds the active stage. FFmpeg children are registered with
PID, start time and command; recovery only terminates matching registered children.
An OS file lock prevents concurrent writers, including simultaneous starts.
Raw-frame writes have a watchdog, since a stalled encoder can block before `wait`.
Probes and QA frame grabs have timeouts. Long jobs use
`GILDED_ECHO_FFMPEG_TIMEOUT_FACTOR` (default 20 times media length, minimum 600 s).
Unfinished `.part` exports and segments are removed on recovery; committed clips
and chapter keys are checkpoints. Rerun the same command to resume. Stage timings,
CPU time, memory samples and model statistics are logged in `production_log.json`.

Monitoring uses `ps`, `ioreg`, `sysctl` and read-only `pmset` on macOS; restricted
sandboxes may block access. GPU readings describe the system Metal GPU, including
other apps; VideoToolbox's media engine is not measured by this counter. Available
memory is sampled, not a promise that allocation cannot fail. Linux uses
`/proc/meminfo`; GPU figures are null where unavailable.

## Reproduce measurements

```bash
# Short real-production comparison, including software and H.264 alternatives:
.venv/bin/python benchmark.py scripts/rise-and-fall-of-nokia.json --chapters 0 --beats 2 --configs legacy,eco,balanced,performance,balanced-software,balanced-h264 --cooldown 15 --name my-smoke-benchmark --timeout 600
# Representative two-chapter comparison; each configuration starts cold:
.venv/bin/python benchmark.py scripts/rise-and-fall-of-nokia.json --chapters 0-1 --configs legacy,eco,balanced,performance,balanced-software,balanced-h264 --cooldown 90 --name my-production-benchmark --ai
.venv/bin/python -m pytest -q
.venv/bin/python tools/audit_ffmpeg.py
```

Each benchmark name must be new to avoid overwriting results. Inputs must already
have completed voice and visuals stages. Outputs are isolated under
`output/benchmarks/<name>/`, including `performance_report.json`,
`performance_report.md`, render logs, per-encode logs, output MP4s and VMAF data.
The lossless reference can use tens of GB; its segment cache is removed after
measurement. `--no-reference` skips quality measurement, not pretends it passed.
The optional AI benchmark requires an accessible Ollama model and reports cold
and warm inference calls, hits and model memory release. No paid requests are made.

A render benchmark excludes source acquisition and TTS and is not a full
end-to-end production cost. A/V stream alignment and sampled subtitle visibility
are automated checks, not proof of semantic lip sync or perfect editorial captions.
VMAF/SSIM/PSNR compare the same authored frames; human review still matters.
One short run is sensitive to background load and thermal history; use repeated
longer runs for purchasing decisions. No machine-hour prices are assumed.

## Invocation audit

`docs/ffmpeg_inventory.json` inventories references and subprocess boundaries in
all repository Python modules, including vendor code. Production paths are
`studio.py`, `graphics.py`, `qa.py`, visual poster extraction in `cinematic_v2.py`,
and capability probes in `encoding.py`/`doctor.py`. Production render subprocesses
use lifecycle registration. Older renderers in `src/` and preview helpers now use
`media_process.py` for binary selection, encoder probing, thread budgets and bounded
execution. Their original filter graphs remain; production should use `studio.py`.

ACE-Step under `tools/ACE-Step-1.5` is not called by production. Its direct FFmpeg
MP3 export already has a 120 s timeout and temporary WAV cleanup. Its Opus/AAC
exports use torchaudio's FFmpeg backend; training decoding uses torchcodec with a
soundfile fallback. These paths have no video encoding to accelerate and were
left unchanged. Their model/training lifecycle is outside this production worker.

## Measured validation on this Mac

The fresh comparison used the same 20.4 s / two-shot production subset in every
configuration. These are measured renders, not forecasts for a 20-minute film.
See [the full human-readable report](performance_report.md) and
[raw measurements](performance_report.json).

| Configuration | Render wall time | CPU time | Peak process-tree RSS | VMAF mean | Output |
|---|---:|---:|---:|---:|---:|
| Legacy software | 69.8 s | 387.3 s | 1434.1 MB | 97.016 | 35.4 MB |
| ECO, HEVC hardware | 18.9 s | 30.6 s | 682.1 MB | 97.031 | 43.7 MB |
| BALANCED, HEVC hardware | 16.5 s | 33.8 s | 804.9 MB | 97.031 | 43.7 MB |
| PERFORMANCE, HEVC hardware | 16.6 s | 33.8 s | 943.1 MB | 97.031 | 43.7 MB |
| BALANCED, software H.264 | 87.3 s | 352.0 s | 1261.1 MB | 97.305 | 29.7 MB |
| BALANCED, hardware H.264 | 19.1 s | 39.4 s | 805.6 MB | 96.680 | 55.9 MB |

On this sample, BALANCED hardware reduced elapsed render time by 76.4%, CPU time
by 91.3%, and sampled peak RSS by 43.9% versus legacy. File size grew by 23.2%.
Software BALANCED was slower than legacy despite consuming less CPU time;
higher PERFORMANCE concurrency did not improve this small workload. These
results support ECO/BALANCED on this Mac, not a universal hardware speed claim.
All outputs decoded without errors; all 10 sampled subtitle cues were visible,
with no text in the one sampled gap. Video/audio end offsets were −16.7 ms.

The final resume implementation preserved byte-identical output. After a one-time
upgrade of the old export cache stamp, an unchanged rerun took 2.5 s and added
zero encode-log entries. Two real vision checks took 22.9 s cold; the warm pass
made zero model calls with two cache hits (100%). Ollama resident memory fell
from 3529.2 MB to 39.2 MB after unloading. The warm duration rounded to 0.0 s at
one-decimal precision; this does not mean the operation took literally no time.

Cold measurements preceded the final export-cache and soundtrack allocation
refinements. Warm validation used the final production implementation and checked
unchanged output bytes. Background applications and short-lived process sampling
limit precision. The earlier 247.7 s comparison is preserved separately as
historical evidence; no new full-documentary benchmark was run.

To repeat the additional resume and AI checks after a new benchmark:

```bash
.venv/bin/python tools/validate_performance.py output/benchmarks/my-smoke-benchmark --ai
```

Source downloads now share identical bytes through content-addressed hard links
where supported, while keeping separate production filenames and attribution.
These source files are immutable: replace files atomically rather than modifying
their bytes in place. Filesystems that cannot hard-link retain independent copies.

Follow-up reliability checks ensure benchmark deadlines are reported as failures
(exit code 124), even when a child exits cleanly during termination. Vision-model
release is idempotent and uses the inference gate, so cleanup cannot overlap an
active model call. Binary version probes also have a 30 s timeout. These changes
do not alter or replace the recorded benchmark measurements.

Additional production fixes:

- Encoder and filter limits can be set independently with `GILDED_ECHO_ENCODER_THREADS`
  and `GILDED_ECHO_FILTER_THREADS`. Each overrides the corresponding part of
  `GILDED_ECHO_THREADS`, leaving frame drawing unchanged. For example:

  ```bash
  GILDED_ECHO_THREADS=4 GILDED_ECHO_ENCODER_THREADS=2 GILDED_ECHO_FILTER_THREADS=1 .venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile balanced
  ```

- Narration and Short CTA WAVs commit atomically. Corrupted or unreadable old
  narration checkpoints become cache misses. Voice caches distinguish languages
  while preserving existing default British-English checkpoints.
- Narration synthesis shares the local inference gate with vision and text.
  Shorts synthesize all missing CTAs using one model before rendering, then clear
  the model references and unused device allocator blocks.
- Shorts cache identities include narration, score and CTA audio content. Cached
  and newly rendered Shorts must pass duration checks. A failed replacement keeps
  the previous completed export intact.
- Benchmark decoding and VMAF workers now also respect thread budgets.

A separate isolated real-production Short was rendered and then rerun unchanged.
Its 46.0 s ECO export took 36.1 s for the Shorts stage (88.3 CPU s, sampled peak RSS
541 MB). The cached rerun took 1.2 s (0.9 CPU s), with no new encoding. Original
production deliverables were left untouched. Detailed stream/decode validation is
in [shorts_validation.json](shorts_validation.json). This is a functionality and
resume check, not a before/after quality benchmark for Shorts.

Production now also uses the preventive financial controls documented in
[COST_ENGINEERING.md](COST_ENGINEERING.md). Performance benchmark configurations
count as separate production attempts. For an explicitly isolated operator
benchmark, use the finite benchmark policy and a separate ledger:

```bash
GILDED_ECHO_FINANCIAL_POLICY=config/financial_policy.benchmark.v1.json GILDED_ECHO_FINANCE_DB=output/benchmarks/operator-finance.sqlite3 .venv/bin/python benchmark.py scripts/rise-and-fall-of-nokia.json --chapters 0 --beats 2 --configs legacy,eco,balanced,performance,balanced-software,balanced-h264 --cooldown 15 --name cost-metered-performance-check --timeout 600
```

That opt-in policy permits eight daily benchmark production starts and keeps the
same monetary budgets, per-production execution limit and disabled premium
footage. It is not a customer subscription policy. Existing financial commitments
remain charged to the ledger where they were admitted.

# Topic-to-video command

Create a documentary production from a topic and target runtime with one command.
After the one-time contact setup below, no `--contact` flag is needed:

```bash
.venv/bin/python topic_to_video.py \
  --topic "How Blockbuster Lost Everything to Netflix" \
  --duration 12
```

The configured contact is included in the retriever's Wikimedia User-Agent. Missing
contact configuration stops the command before script authoring or video production.

The command uses the local Ollama text model (default `qwen3:8b`) to create a
chapter outline, narration beats, and visual search directions. It then hands the
canonical script to the maintained `studio.py ... all` pipeline, which generates
Kokoro voice-over, timed and burned-in captions, visuals, the automatic original
background score, a final MP4, and production/upload/QA reports.
Script authoring is metered against the same finite budget as production. The
authoring model's scoped terms review is checked before its first inference call;
the command stops if the configured compliance context does not permit that use.

## One-time setup

- Install the project's dependencies, FFmpeg with subtitle support, and Ollama.
- Pull the configured text model and make sure Ollama is running.
- Save an identifying contact in the existing project `.env`, preserving its other
  settings, or pass `--contact` on each run. `GILDED_ECHO_CONTACT` remains supported
  as a fallback.
- Run `python doctor.py` to check the local production machine before a long run.

```dotenv
GILDED_ECHO_WIKIMEDIA_CONTACT=YOUR_REAL_EMAIL_OR_CONTACT_URL
```

After replacing that placeholder in `.env`, `--contact` can be omitted. Do not use
a fabricated address to bypass this configuration check.

Custom music can be selected in the same command. Put the audio file under this
project's `assets/music/` directory:

```bash
.venv/bin/python topic_to_video.py \
  --topic "The rise and fall of the Aztec Empire" \
  --duration 12 \
  --music assets/music/my-track.mp3
```

When `--music` is omitted, the maintained pipeline generates a procedural score.
Optional settings include `--model`, `--profile eco|balanced|performance`,
`--budget-usd`, and `--contact`. The default finite production cap is `$1.00`;
this is a safety limit, not a price estimate. Durations from 1 to 60 minutes are
accepted, though longer projects need substantial compute, storage and time.
If the default text model has not been approved for the active compliance context,
record the required scoped provider review or select an appropriately reviewed
model before running the command; the tool does not bypass provider policy.
The verified local provider configuration and its remaining publication/SaaS
boundaries are documented in [PROVIDER_PREFLIGHT_RESOLUTION.md](PROVIDER_PREFLIGHT_RESOLUTION.md).

## Short responses, checkpoints and resume

A short but useful model response is retained. The writer asks for the remaining
narration with chapter context, instead of aborting immediately or padding the
script by repeating text. Identical beats (ignoring case, punctuation and spacing)
do not count toward runtime. The final script must still meet the 90–115% word
count tolerance, and each chapter must reach at least 90% of its target.

Requests are bounded per chapter: four for a normal 280-word chapter, with a
bounded larger allowance for chapters split across multiple 420-word parts.
Request counters are saved before inference and do not reset on resume. Models
that repeatedly add insufficient or duplicate text still stop production.

After a duplicate response, or when the ordinary request cap is exhausted, the
writer switches to a separate focused editorial addition. This asks for new
analysis of mechanisms, limitations and trade-offs using the existing chapter
premise, without supplying the prior introduction to copy. It does not authorize
new unsupported dates, figures, quotations or named policies.

This recovery phase allows **at most two requests per chapter**, saved separately
from the original `parts` counter. It can recover an older exhausted checkpoint
without deleting its history. Resume never resets either counter. Recovery requests
are also recorded as retries in the financial ledger; retry-disable settings,
token/time caps, budgets and administrative blocks remain authoritative. A model
that repeats its draft in both recovery requests still stops. Added analysis is
unverified draft material and still needs factual and editorial review.

The outline, accepted chapter beats, request counts and original authoring inputs
are stored in `<production>/.gilded_echo/authoring_checkpoint.json`. Resume with
the existing production **slug**, keeping the same topic, duration, model and music:

```bash
.venv/bin/python topic_to_video.py \
  --topic "How Blockbuster Lost Everything to Netflix" \
  --duration 12 \
  --resume how-blockbuster-lost-everything-to-netflix-6629b76a
```

That last slug is the existing failed production from this local run; use the
folder printed by the CLI for another production. Completed chapters are reused.
Older failed runs without this new checkpoint can recover compatible responses
from the persistent model cache; cache recovery never initiates inference.

Resume reuses the financial production and its remaining budget/time/token limits;
it does not create another production-start allowance, top up the budget or clear
administrative blocks. Authoring writes `cost_report.json`/`.md` after success or
failure once financial admission succeeds. The CLI prints actual checkpoint and
report paths, and holds the production lock to prevent competing authoring runs.

## Outputs and review gate

- The generated canonical script is saved under
  `output/productions/generated_scripts/` (or `<GILDED_ECHO_OUTPUT_ROOT>/generated_scripts/`).
- Production assets and the final MP4 are under
  `output/productions/<generated-slug>/` (or `GILDED_ECHO_OUTPUT_ROOT`).
- Captions are included in the video and available as sidecar subtitle files.
- The CLI prints the final MP4 path and QA report path when those outputs exist.
- Topic scripts initialize an empty Shorts list. Independently authored Shorts
  specifications can be added to the saved script for the maintained Shorts stage.

Generated narration is **not independently researched or fact-checked**. The
command intentionally does not invent citations or mark generated claims as
verified. Consequently, the existing QA/compliance gates can mark the output
`BLOCKED`; inspect `qa/qa_report.md`, verify claims and media rights, and resolve
every blocker before publishing. The command never publishes or uploads video.

The target runtime is estimated from approximately 140 spoken words per minute;
actual duration varies with TTS timing and pauses. The workflow stops before
rendering if generated narration is outside the accepted word-count tolerance.

For an edited canonical script, optional `target_duration_seconds` sets a measured
presentation runtime. For example, `720` targets twelve minutes. The voice stage
uses pitch-preserving FFmpeg `atempo` on the assembled narration, while retaining
the original per-beat voice cache. Captions, shot cuts, graphic cues and Shorts use
the adjusted timeline. Tempo changes outside 0.75–1.35 stop with an instruction to
edit the script. Listening and editorial approval are still required.

Resume an independently edited script through `studio.py`, so topic authoring
does not replace the editorial changes:

```bash
.venv/bin/python studio.py \
  output/productions/generated_scripts/how-blockbuster-lost-everything-to-netflix-6629b76a.json \
  all --profile balanced --budget-usd 1.00
```

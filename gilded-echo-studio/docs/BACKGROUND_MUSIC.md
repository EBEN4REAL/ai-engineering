# Background music

Updated 14 December 2026 (Africa/Lagos).

New productions generate an instrumental background score automatically when no
imported music is selected. The main `studio.py` workflow and the older
`ProductionEngine.produce` adapter use the same generator. No music API, model
download, reference recording or imported sample is involved.

Each film's title, summary and narration determine a reproducible musical identity.
The arrangement varies harmony, transposition, rhythmic patterns, piano motifs,
instrument balance and room sound. Five styles are available: `cinematic`,
`investigative`, `reflective`, `uplifting` and `ambient`. Auto selection uses simple
English editorial signals and narrative position. These rules do not understand
every topic, language or emotional nuance; listening and editorial adjustment
remain necessary. They do not infer historical facts or authentic period music.

Chapter titles and narration guide `hook`, `curious`, `build`, `crisis`, `struggle`,
`somber` and `resolve` sections. Chapter-title signals take precedence over context
in the narration. Somber endings retain their mood; reflective/ambient sections
use restrained impacts. Sections crossfade at narration chapter boundaries. Auto
tempo follows the selected mood; an explicit tempo stays fixed.

## Configuration

No `score` block is required. To override the automatic arrangement:

```json
"score": {
  "style": "investigative",
  "energy": 0.65,
  "tempo": 78,
  "seed": 23,
  "variation": 0,
  "moods": ["hook", "curious", "crisis", "somber", "resolve"]
}
```

`moods` must contain one supported mood per chapter; omit it for automatic moods.
A chapter's `"music_mood": "somber"` overrides its corresponding list/auto mood.
`tempo` accepts 40–160 BPM, `energy` accepts 0.1–1, and `music_volume` accepts 0–1.
Seed and variation accept integers from 0 to 4294967295. Changing `variation`
requests a different theme for the same film. The seed is combined with content,
so copying a seed across different films does not select one shared recording.
Unknown options and invalid values fail admission/preflight.

Existing explicit `moods`, `tempo` and `seed` settings remain supported. Their new
content-specific arrangement regenerates once after this generator change.
Existing completed exports are untouched until the operator reruns production.

An existing nonempty `music` track list is preserved when `score` is omitted.
An explicit `score` object or `true` selects generated music instead. To disable
generated music, set `"score": false`; remove imported tracks as well for silence.
Imported tracks retain their asset-specific licensing requirements.

## Generation, reuse and mixing

The generated `score.wav` is stereo 48 kHz / 24-bit PCM. `score.json` records its
content fingerprint, actual plan, chapter timing, generator hash and audio checksum.
Retries reuse the score only after checking its configuration, readable audio,
sample rate, channel count, exact length and checksum. Changed content/settings,
missing data or damaged audio cause regeneration. Failed generation preserves the
previous completed score and cleans the temporary WAV.

The main renderer keeps narration ducking and its existing final loudness controls.
Shorts reuse the corresponding parent score segment; they do not generate another
track per platform. Changing music invalidates the final audio/export cache while
compatible picture intermediates remain reusable. Regenerate Shorts after changing
the parent score to update their soundtracks. The older adapter preserves its
quieter background mix and accepts `score_config=False` to disable auto generation.

Generation and cache reuse are metered locally; resource time remains part of its
owning production stage. No unobserved provider charge or dollar saving is claimed.
Music provenance records the actual generator, arrangement and WAV checksum.
Automatic generation does not confer legal clearance or editorial approval.

```bash
# Use the actual selected script and its existing narration timeline.
.venv/bin/python preflight.py --script YOUR_SCRIPT.json --stages score --profile balanced --budget-usd 1.00
.venv/bin/python studio.py YOUR_SCRIPT.json score --profile balanced --budget-usd 1.00

# Update the final soundtrack, reusing compatible picture caches.
.venv/bin/python studio.py YOUR_SCRIPT.json render --profile balanced --budget-usd 1.00
.venv/bin/python studio.py YOUR_SCRIPT.json shorts --profile balanced --budget-usd 1.00

.venv/bin/python -m pytest -q tests/test_music.py tests/test_studio.py
.venv/bin/python tools/validate_music.py --out output/music-validation
```

The $1 example is a configured spending cap, not a verified film production cost.
No content is published by these commands.

## Validation

The complete automated suite passed **530 tests in 32.65 seconds**. A native
six-second render/package fixture with automatic music reached `awaiting_approval`;
its generated score checksum matches its provenance receipt and its composition
operation is metered once. The fixture is engineering evidence, not the third
documentary, a narration quality certificate or commercial clearance.

Three original 12-second stereo listening samples were generated at 48 kHz / 24-bit
PCM: investigative, reflective and uplifting. Finite samples, duration, channel
count and peak/RMS checks passed. Human listening approval remains false.
Results are recorded in [music_validation.json](music_validation.json).

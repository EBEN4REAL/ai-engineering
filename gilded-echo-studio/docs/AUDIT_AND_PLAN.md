# Gilded Echo Studio: audit against CLAUDE.md and implementation plan

Date: 10 December 2026. First end-to-end demonstration: *The Rise and Fall of Nokia*.

Commercial (SaaS) readiness is covered separately in [COMMERCIAL_READINESS_AUDIT.md](COMMERCIAL_READINESS_AUDIT.md), [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md), [COMMERCIALIZATION_ROADMAP.md](COMMERCIALIZATION_ROADMAP.md), [TECHNICAL_DEBT.md](TECHNICAL_DEBT.md) and [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md). As of that pass the suite has 138 tests.

## 1. What already worked (kept as is)

| Area | Where | Notes |
|---|---|---|
| Script-driven pipeline (voice → score → visuals → review → render → kit → shorts) | `studio.py` | Each step is resumable; unchanged beats, picks and shots are reused from cache. |
| Narration | Kokoro (local, free), per-beat cache, lexicon for names | Word timestamps drive the subtitles and graphic timing. |
| Original music | `score.py` | Chapter moods; ducked under the voice; loudness normalised to −14 LUFS. |
| Exact, licence-checked visuals | `commons_asset`, `pixabay_asset` | Commons: PD, CC0, CC BY only (no SA/NC/ND). Pixabay licence. Picks cached in `visuals/picks.json`. |
| Original animated graphics | `graphics.py` | Charts read real CSV series (`data/series`); counters, bars, quotes, verdict stamps, Snake animation. |
| Full-frame 1080p30 H.264 | `render_image`, `render_video` | Cover-crop, Ken Burns, framed "print" for small archival photos, crossfades, chapter cards. |
| Burned-in subtitles | `subtitles` filter (ffmpeg-full) | Plus `captions.srt`. |
| Shorts | `step_shorts` | 1080x1920, word-by-word captions, spoken CTA, poster end card, upload kit. |
| Thumbnails | `make_thumbnail.py`, `make_short_thumbnail.py` | Real licensed photos, 2–5 words. |

Legacy pipelines (`main.py`, `generate.py`, `produce.py`, `cinematic_v2.py` search code, `src/production_engine.py` and friends) overlap with `studio.py`. They were not deleted. `studio.py` still imports `cinematic_v2` for downloads and search fallback.

## 2. Gaps against CLAUDE.md, in priority order

| # | Requirement (section) | Status before | Done in this pass |
|---|---|---|---|
| 1 | Automated QA and a publish gate (§22–23) | Missing | `qa.py` + `studio.py … qa`. Checks format, duration, loudness and true peak, and samples real frames: burned-in subtitles (compared against the subtitle-free picture), black bars, blank frames, repeated footage. Also checks chapters, unresolved shots, placeholders, licences, research statuses, package completeness and Shorts. Output: scorecard, BLOCKED / NEEDS WORK / READY FOR HUMAN REVIEW, and frame contact sheets. |
| 2 | Attribution manifest (§18) | Credit lines only | `attribution.json` / `.csv`: asset id, scene timecode, source URL, creator, licence and URL, download date, modifications, required credit, verification status. CC BY crops are credited "(cropped)". |
| 3 | Research manifest and fact-check report (§7) | A flat source list | `research` in the script, with claim, beats, sources (URL, date), status and note. The kit writes `research_manifest.json` and `fact_check.md`. Unverified claims block publication. |
| 4 | Publishing package (§6, §17) | Description, chapters, tags, titles | 10 title candidates and 3 to test. 3 title–thumbnail pairs with composition prompts. Pinned comment, community post, end screen, playlist, cluster, disclosure guidance. `captions.vtt`, `publishing_schedule.md`, and an `.srt` per Short. |
| 5 | Resilience (§20–21) | Interrupted renders could leave half-written clips that counted as finished | Clips, the final video and Shorts render to `.part.mp4` and are renamed only when complete. Every step's time and status goes to `production_log.json`. |
| 5b | Picture/voice sync (§21–22) | **Found in the first Nokia render:** an earlier interrupted render left five cold-open clips valid but short (ffmpeg closes files cleanly when stopped). One short clip ends every crossfade after it, so the picture ran 59 s ahead of the narration from 1:17 on. The container duration (set by the audio) still looked right, so nothing noticed. | Reused clips must have their full length (`clip_ready`), otherwise they are re-rendered. Each chapter, `visuals.mp4` and the final picture are measured, and the render stops on a shortfall. Assembled chapters are cached by their clip list, so re-renders only rebuild chapters that changed. QA blocks when the **video stream** duration differs from the narration. Shorts' cache keys include the source picture, so they are remade after a re-render. Covered by an ffmpeg integration test. |
| 5c | Frame-level visual QA (§12, §22) | Reviewing all 119 sampled frames of the Nokia render by eye found problems the checks missed: a cold-open stock clip that was black for 6 s; statement cards blank for 5–6 s waiting for a late cue word; counters showing a frozen "€0.00 BILLION" beside the Microsoft deal (misleading at a glance); verdict notes and a 4-bar chart's source line running into the subtitles; one stock clip's night sky flagged as letterbox bars. | **Graphics (VERSION 5):** verdict cards and bar charts are laid out inside a subtitle-safe area (`SAFE_BOTTOM` = 0.80 H). Counters fade their number in only when it starts counting. Un-cued bars follow the last cue in order. The verdict kicker opens the shot. **QA:** picture checks run on the subtitle-free frame. `empty_picture` flags black or not-yet-drawn frames; bars must hold the same edge in a second frame; deliberate `reuse` callbacks are not reported as duplicates. **Script:** the black clip was replaced with real shoppers, and the empty cards now open on an early cue. |
| 5d | Pacing: a visual change every 4–7 s (§9) | One visual per beat, so long lines held a still photo for 12–16 s (12 such shots in Nokia). QA measured only the mean shot length. | **`cuts`:** a visual can split its beat on spoken cue words (`{"at": "word", ...visual}`) without re-voicing. Nokia gained 11 cuts: real people (a portrait of Tárrega, engineers, buyers, a tower technician), archival photos (Salora 1962, a museum case of Communicators, the 3210) and original counters. **Stable clip names** (by beat, plus a part letter) and per-beat camera moves mean a new cut re-renders only its own beat. **QA** measures *visual changes* (cuts, cards and cued graphic reveals; camera moves don't count), reporting the mean interval and the longest hold with its timecode: Nokia changes every 6.2 s, longest hold 13 s. |
| 6 | Human-centred, honest visuals (§10) | Group photos and old portraits were unusable | `crop`: one face from a group photo, from the full-resolution download. `portrait` graphic: the real photo framed, with a name and a dated caption (e.g. "Pictured in 1972"). `reuse`: deliberate callbacks only. |
| 7 | Tests (§25) | 36 tests | 86 tests (50 new). Offline and deterministic (mocked HTTP), with one local ffmpeg integration test. |
| 7b | Description within YouTube's 5000 limit with full CC BY credits (§17–18) | Nokia's 26 credits gave 6928 bytes | Credits are grouped by licence with short permanent `?curid=` links (page ids recorded at pick time, backfilled for older picks). The kit writes `description.txt` and, if needed, shortens credit titles until the description fits (creator, licence and link always stay); QA blocks an oversize description. |
| 8 | 30–60 s cinematic preview before the full render (§22) | Missing | **Next.** |
| 9 | More providers: Openverse, Library of Congress, NARA, Met, AIC (§11) | Only Commons and Pixabay wired into `studio.py` | **Next.** Moving archival footage is the biggest visual gap for corporate stories. |
| 10 | Sound design: ambience and restrained SFX (§13) | Music only | **Next.** |
| 11 | Analytics ingestion and weekly reports (§19) | Missing | **Phase 4.** Start from YouTube Studio CSV exports; never invent numbers. |
| 12 | Hardware encoding (§20) | libx264 on CPU | Implemented probed VideoToolbox/NVENC with bounded software fallback, profiles, cached exports and measured alternatives. See [PERFORMANCE.md](PERFORMANCE.md) and [performance_report.md](performance_report.md). |

## 3. Copyright and policy risks

- **Pixabay:** some uploads are AI-generated. Curated picks are chosen by eye; cartoon and synthetic clips are rejected.
- **Thumbnail B:** shows Apple's keynote slide (CC BY 2.0 photo; Apple trademarks used editorially). It is flagged for human review in the kit.
- **Secondary sources:** Wikipedia is cited as secondary where no primary URL was captured. QA warns about any claim without a URL.
- **Wikimedia rate limits:** the retriever sends a contact in its User-Agent and backs off on HTTP 429. Ad-hoc scripts must batch titles in one API call.

## 4. Commands

```bash
.venv/bin/python doctor.py                                  # preflight: ffmpeg-full is found automatically
S=scripts/rise-and-fall-of-nokia.json
.venv/bin/python studio.py $S voice
.venv/bin/python studio.py $S visuals --contact "https://example.org/contact"   # or your own contact
.venv/bin/python studio.py $S review                       # contact sheets: check every shot
caffeinate -i .venv/bin/python studio.py $S render         # balanced profile (default); --profile eco | performance
                                                           # profiles, encoders, benchmark: docs/PERFORMANCE.md
.venv/bin/python studio.py $S kit                          # needs thumbnails/ in the production folder first
.venv/bin/python studio.py $S shorts
.venv/bin/python studio.py $S qa                           # publish gate + qa/qa_report.md
.venv/bin/python studio.py $S usage                        # machine time + storage -> usage_report.md
.venv/bin/python studio.py $S prune                        # list stale render clips (add --apply to delete)
.venv/bin/python -m pytest -q
```

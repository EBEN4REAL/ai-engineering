# Third-party provider registry

The machine-readable authority is [provider_compliance.v1.json](../config/provider_compliance.v1.json).
This dated initial registry is an engineering disposition, not legal clearance.
The [commercial audit](COMMERCIAL_LICENSE_AUDIT.md) explains current evidence,
conflicts, alternatives and pending questions.

## Classification and permission fields

| Classification | Effect |
|---|---|
| approved | Reviewed for the limited stated purpose with documented conditions; not a global warranty or blanket customer sublicense |
| restricted | Conditions require a scoped operator/legal review and supporting asset/runtime evidence |
| pending_review | Terms, rights or selected artefact are unresolved; a generic receipt does not authorize commercial use |
| prohibited | Blocked for configured use until an authoritative alternative grant/registry decision resolves it |

Each row records provider name/category, source URL, licence, terms URL, verification
date or explicit null, attempt date, evidence URLs, attribution, restrictions,
rate-limit information and identified legal uncertainties. Permissions separately
cover personal use, commercial content, commercial SaaS, automated retrieval,
modification, source/software redistribution and customer sublicensing. Those
permission values are permitted, conditional, unknown, prohibited or not applicable.
Redistribution is not shorthand for every incorporated video use: stock source
files, models and fonts require separate treatment from finished productions.

`verification_date: null` means current terms were not established; a review attempt
is not a verification. No numeric API quota is invented when it could not be
verified. Provider headers/account agreements can impose stricter limits than the
recorded public default. A licence in SDK metadata never substitutes for model
weights, hosted-service terms, voice rights or result-level media rights.

## Current index

Detailed evidence, attribution and restrictions remain in the JSON to avoid two
independently edited authorities. The following index was generated from it.

| ID / provider | Category | Approval | SaaS permission | Verified | Source / terms |
|---|---|---|---|---|---|

| `programmatic` — Original deterministic graphics/music/synthetic test signals | original | restricted | conditional | 2026-12-11 | Local evidence / unconfigured; see JSON |
| `wikimedia` — Wikimedia Commons | media | restricted | conditional | 2026-12-14 | [primary source](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use) |
| `pixabay` — Pixabay images and videos | media | restricted | unknown | 2026-12-11 | [primary source](https://pixabay.com/service/terms/) |
| `openverse` — Openverse search API | media-search | pending_review | unknown | unresolved | [primary source](https://openverse.org/about) |
| `qwen3-8b` — Qwen3-8B weights (qwen3:8b) | text-model | restricted | conditional | 2026-12-14 | [primary source](https://huggingface.co/Qwen/Qwen3-8B/blob/main/LICENSE) |
| `qwen25vl-3b` — Qwen2.5-VL-3B-Instruct (installed alternate qwen2.5vl:3b) | vision-model | prohibited | prohibited | 2026-12-11 | [primary source](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct/raw/main/LICENSE) |
| `gemma3-4b` — Gemma 3 4B (gemma3:4b) | vision-model | restricted | conditional | 2026-12-14 | [primary source](https://ai.google.dev/gemma/terms) |
| `kokoro-82m` — Kokoro-82M code/weights | tts-model | restricted | conditional | 2026-12-14 | [primary source](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/LICENSE) |
| `kokoro-voice-bm_george` — Kokoro bm_george voice asset | voice | restricted | SaaS unknown; local content conditional | 2026-12-14 | [specific embedding](https://huggingface.co/hexgrad/Kokoro-82M/blob/f3ff3571791e39611d31c381e3a41a3af07b4987/voices/bm_george.pt) |
| `kokoro-voice-unspecified` — Other Kokoro/user-selected voices | voice | pending_review | unknown | 2026-12-11 | [primary source](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) |
| `ollama` — Ollama runtime/Python SDK | software | approved | permitted | 2026-12-11 | [primary source](https://github.com/ollama/ollama/blob/main/LICENSE) |
| `huggingface-hub` — Hugging Face hosting/download service | service | restricted | conditional | 2026-12-11 | [primary source](https://huggingface.co/terms-of-service) |
| `phonemizer` — phonemizer-fork / phonemizer | software | restricted | conditional | 2026-12-11 | [primary source](https://www.gnu.org/licenses/gpl-3.0.html) |
| `espeak-ng` — eSpeak NG and bundled loaders/data | native-software | restricted | conditional | 2026-12-11 | [primary source](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) |
| `ace-step15` — ACE-Step 1.5 optional clone and weights | music-model | restricted | conditional | 2026-12-11 | [primary source](https://huggingface.co/ACE-Music/Ace-Step1.5) |
| `ffmpeg` — FFmpeg actual build | native-software | restricted | conditional | 2026-12-11 | [primary source](https://ffmpeg.org/legal.html) |
| `codec-h264-hevc` — H.264 / HEVC / AAC encoders and hardware frameworks | codec | restricted | conditional | 2026-12-11 | [primary source](https://www.videolan.org/developers/x264.html) |
| `fonts-apple` — macOS system fonts (Avenir/Optima/Arial/Baskerville/Impact) | font | restricted | unknown | 2026-12-11 | [primary source](https://www.apple.com/legal/sla/docs/macOSSequoia.pdf) |
| `fonts-dejavu` — DejaVu fonts | font | approved | permitted | 2026-12-11 | [primary source](https://dejavu-fonts.github.io/License.html) |
| `fonts-liberation` — Liberation 2 fonts (new Linux image) | font | approved | permitted | 2026-12-11 | [primary source](https://github.com/liberationfonts/liberation-fonts/blob/main/LICENSE) |
| `score-programmatic` — score.py procedural music and effects | music | approved | permitted | 2026-12-11 | [primary source](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| `youtube-audio-library` — YouTube Audio Library / sound effects | music | restricted | unknown | 2026-12-11 | [primary source](https://support.google.com/youtube/answer/3376882) |
| `music-imports` — Imported music/sound effects without receipts | music | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `user-supplied` — Customer-supplied assets/recordings | media | restricted | conditional | unresolved | Local evidence / unconfigured; see JSON |
| `met-open-access` — The Met Open Access (optional alternative) | museum | restricted | conditional | 2026-12-11 | [primary source](https://www.metmuseum.org/hubs/open-access) |
| `smithsonian-open-access` — Smithsonian Open Access (optional alternative) | museum | restricted | conditional | 2026-12-11 | [primary source](https://www.si.edu/termsofuse) |
| `research-sources` — Publisher/government/museum research citations | research | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `youtube-disclosure` — YouTube destination disclosure policy | platform | restricted | conditional | 2026-12-11 | [primary source](https://support.google.com/youtube/answer/14328491) |
| `transcription-unconfigured` — transcription model | unconfigured | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `image-generation-unconfigured` — image generation model | unconfigured | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `video-generation-unconfigured` — video generation model | unconfigured | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `hosted-inference-unconfigured` — hosted inference/API vendor | unconfigured | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `stock-unconfigured` — other stock footage/image provider | unconfigured | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `python-packages` — Installed Python component bundle | software | restricted | conditional | 2026-12-11 | Local evidence / unconfigured; see JSON |
| `fonts-liberation-v1` — Liberation 1.x fonts (prior image) | font | restricted | conditional | 2026-12-11 | [primary source](https://github.com/liberationfonts/liberation-fonts/blob/main/LICENSE) |
| `apple-system-voices` — Apple System Voices / Personal Voice (not active) | voice | prohibited | prohibited | 2026-12-11 | [primary source](https://www.apple.com/legal/sla/docs/macOSSequoia.pdf) |
| `whisper-small-en` — Whisper small.en / faster-whisper legacy helper | transcription-model | restricted | conditional | 2026-12-11 | [primary source](https://huggingface.co/Systran/faster-whisper-small.en) |
| `qwen25vl-7b` — Qwen2.5-VL-7B-Instruct (optional alternative) | vision-model | restricted | conditional | 2026-12-11 | [primary source](https://huggingface.co/Qwen/Qwen2.5-VL-7B-Instruct) |
| `bls-data` — U.S. Bureau of Labor Statistics data API | research-data | restricted | conditional | 2026-12-11 | [primary source](https://www.bls.gov/developers/termsOfService.htm) |
| `fhfa-hpi` — FHFA House Price Index data | research-data | restricted | conditional | 2026-12-11 | [primary source](https://www.fhfa.gov/about/fhfa-policies/website-privacy-policy) |
| `research-data-imports` — Bundled/imported chart data without source receipts | research-data | pending_review | unknown | unresolved | Local evidence / unconfigured; see JSON |
| `youtube-publishing` — Youtube official publishing API (unconfigured) | publishing-api | pending_review | unknown | unresolved | [primary source](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert) |
| `facebook-publishing` — Facebook official publishing API (unconfigured) | publishing-api | pending_review | unknown | unresolved | [primary source](https://developers.facebook.com/documentation/video-api/guides/reels-publishing) |
| `instagram-publishing` — Instagram official publishing API (unconfigured) | publishing-api | pending_review | unknown | unresolved | [primary source](https://developers.facebook.com/documentation/instagram-platform/content-publishing) |
| `tiktok-publishing` — Tiktok official publishing API (unconfigured) | publishing-api | pending_review | unknown | unresolved | [primary source](https://developers.tiktok.com/docs/en/content-posting-api-get-started) |

## Configuration and review

```bash
.venv/bin/python -m compliance registry
.venv/bin/python -m compliance audit-local --out docs/licensing_inventory.json
.venv/bin/python -m compliance inventory --out docs/software
```

Trusted deployment configuration can select `GILDED_ECHO_PROVIDER_REGISTRY` and
`GILDED_ECHO_PUBLICATION_POLICY`. Customers cannot supply these paths as production
configuration. A provider review receipt binds its exact row fingerprint and usage
context. Changed terms/permissions invalidate old packages; the default verification
age is bounded by the publication policy. Unknown or prohibited permissions cannot
be turned into approval by an asset's name, a free API key or a mutable checkbox.

Commercial inference/retrieval checks happen before applicable new model/provider
calls. A legal-review stop preserves completed work and leaves the job awaiting
review. Rendering cached/local material for internal inspection is distinct from
authorized customer delivery. Model/voice identity, asset rights, historical
classification, research and disclosure are independently checked at publication.

To add a provider: identify its exact checkpoint/service/version and primary terms;
record all usage dimensions and uncertainties; preserve required notices; obtain
appropriate human/legal review of downstream use; configure its adapter's quotas,
financial admission and provenance; then test it without paid live activation.
Do not copy a permissive licence from another model size or a software wrapper.

A possible vision alternative is the specifically reviewed Apache-labelled
Qwen2.5-VL **7B** card, distinct from the 3B research licence. It remains a candidate,
not an installed or performance-approved replacement. Review actual weights and
benchmark the 24 GB Mac workload before selecting it. Open museum resources and
procedural generation can reduce dependence on unclear stock automation; neither
strategy erases asset, consent or factual review.

See [provenance/review commands](CONTENT_PROVENANCE_POLICY.md),
[AI disclosure rules](AI_DISCLOSURE_POLICY.md), and [third-party notices](../THIRD_PARTY_NOTICES.md).

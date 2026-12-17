# Commercial licensing and content compliance audit

Current local provider admission update (14 December 2026): see [PROVIDER_PREFLIGHT_RESOLUTION.md](PROVIDER_PREFLIGHT_RESOLUTION.md). The initial audit below remains historical evidence; the newer technical assessment does not establish output or SaaS rights.

Reviewed 11 December 2026 against repository code, installed distributions, local
model metadata, the prior Linux image, and the primary sources linked below.
**The application is not declared legally cleared for commercialization.**
Automated gates check evidence and configured policy; legal conclusions, consent,
contract interpretation and jurisdiction remain appropriate human/legal work.

Initial engineering verification is recorded in [licensing_validation.json](licensing_validation.json):
423 automated tests passed; native macOS and Linux ARM64 containers rendered real
six-second 1080p H.264/AAC fixtures with matching audio/video timing. The composed
service blocked both media delivery and final completion for unresolved rights,
kept reports accessible and preserved media through review checkout/checkpoint
commit without reencoding. API/core/voice-worker images built successfully.
The later [combined content/compliance validation](content_validation.md) records
465 passing tests and the additional cover, inventory, scheduling and distribution
boundaries. Neither validation constitutes legal clearance.

## Observed scope and material findings

The [local inventory](licensing_inventory.json) records seven local media files,
three installed Ollama tags and 71 research reference entries. The initial native
[software inventory](software/software_inventory.json) contains 113 Python
distributions, with 283 captured licence/notice files and seven direct review flags.
All package entries remain pending review: absence of an automatic flag is not
approval. The [CycloneDX SBOM](software/sbom.cdx.json) is an initial component list,
not exhaustive model/native/vendored provenance. Each new Linux image generates a
separate Python/native inventory; the native authoring inventory is not a claim
about every container or the optional ACE-Step environment.

| Dependency/use | Finding and current disposition |
|---|---|
| Text: `qwen3:8b` | Upstream Qwen3-8B declares Apache-2.0; exact model/quantization, notices and output accuracy still need review. [Model card](https://huggingface.co/Qwen/Qwen3-8B). |
| Alternate vision: `qwen2.5vl:3b` | Upstream 3B LICENSE grants research/evaluation use and requires a separate commercial licence. The installed Ollama tag embeds Apache text, creating an unresolved conflict. Commercial use is blocked; favorable wrapper metadata is not treated as authoritative relicensing. [Upstream licence](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct/raw/main/LICENSE). |
| Default vision: `gemma3:4b` | Gemma's terms explicitly cover hosted services and impose downstream conditions/use restrictions. This is a restricted model requiring scoped review, not an Apache/MIT model. [Gemma terms](https://ai.google.dev/gemma/terms). |
| Kokoro narration / `bm_george` | Code/weights are Apache-labelled; the model card supports production deployment. Voice identity/consent, exact embeddings and client use remain separate questions. Training-data disclosures are not a legal warranty. [Model card](https://huggingface.co/hexgrad/Kokoro-82M), [voice listing](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md). |
| TTS runtime | `phonemizer-fork` declares GPL-family terms; eSpeak NG/native voice data and `num2words` LGPL duties remain separate. In-process proprietary combinations and conveying workers require review. [Phonemizer licence](https://github.com/bootphon/phonemizer/blob/master/LICENSE), [eSpeak licence](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING). |
| Transcription | `src/subtitles.py` selects faster-whisper `small.en`; this is a legacy engine helper, not the current studio alignment stage. Review the exact MIT-labelled converted checkpoint, code and recording rights. [Converted model](https://huggingface.co/Systran/faster-whisper-small.en), [code licence](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE). |
| Image/video generation and hosted APIs | No concrete paid generation vendor/checkpoint is enabled in the SaaS adapter. Generic interfaces do not establish licences, API permission, customer rights or data-processing terms. Registry entries stay pending. |
| Optional ACE-Step 1.5 | The inspected clone/code and published model card declare MIT. Auxiliary checkpoints, reference audio and musical similarity remain separate. The active `score.py` generator does not use this clone. [Project](https://github.com/ACE-Music/ACE-Step-1.5), [weights](https://huggingface.co/ACE-Music/Ace-Step1.5). |
| FFmpeg/codecs | Observed native FFmpeg 9.1 enables GPL/version3/x264/x265 and VideoToolbox; no `--enable-nonfree` flag was observed. Build-specific distribution/source obligations and codec patents need review. Hardware encoding does not establish patent clearance. [FFmpeg legal guidance](https://ffmpeg.org/legal.html). |
| Fonts | Native macOS 15.7.9 uses system fonts under the applicable Apple terms. The prior Debian image installed Liberation **1.07.4**, whose actual notice was GPLv2 with exceptions, not OFL. New images explicitly install Liberation **2** and retain its notice alongside DejaVu notices. [Apple agreement](https://www.apple.com/legal/sla/docs/macOSSequoia.pdf), [Liberation 2 package](https://packages.debian.org/bookworm/fonts-liberation2), [DejaVu licence](https://dejavu-fonts.github.io/License.html). |

Apple system/Personal Voice terms are distinct from font terms and restrict the
specified voice uses to personal/noncommercial contexts. They are blocked as a
commercial fallback. The current narrator is Kokoro, not Apple's system voice.
The software inventory directly flags missing/unclear notices in `ctranslate2`,
`espeakng-loader`, `flatbuffers`, `kernels` and `tokenizers`, alongside the
`num2words`/phonemizer copyleft review. This does not assert those packages are
unlicensed; it identifies missing evidence in the captured distribution files.

## Media, music and research

Commons is an asset catalogue, not a universal licence. Inspect the file page,
original work/reproduction, creator, jurisdiction, changes and noncopyright rights.
PDM is a status assertion. CC BY needs the applicable credit/licence/change
information; CC0 does not waive unrelated privacy/publicity/mark rights. The default
pipeline does not implement ShareAlike adaptation delivery or NC/ND commercial
adaptations. [Commons reuse guidance](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia),
[CC BY 4.0 legal code](https://creativecommons.org/licenses/by/4.0/legalcode.en).

Pixabay's current terms distinguish creative incorporated works from prohibited
standalone distribution; minor crops/resizing do not automatically solve this.
Its API docs specify a default 100 requests/60 seconds per key, mandatory caching
and restrictions on systematic automation. Subscription automation, client rights
and cross-customer reuse are **not established** by the founder's API key. The SaaS
permission remains unknown and commercial retrieval is blocked pending resolution.
[Content terms](https://pixabay.com/service/terms/), [API conditions](https://pixabay.com/api/docs/).

Openverse is a search intermediary. Per-result source/licence verification is
required. Several official API consumer/rate-limit pages could not be retrieved
in this audit; no remembered numeric quota or blanket approval is substituted.
The registry retains this uncertainty. [API entry point](https://api.openverse.org/v1/).

`assets/music/documentary.mp3` and the other local media have no inspected
creator/source/client-licence receipts. A filename is not proof of YouTube Audio
Library origin. Per-track terms, attribution, source and destination/client rights
must be established. The Nokia and financial-crisis scripts instead configure the
procedural score, whose original signals avoid imported samples but do not prove
copyright eligibility or application ownership. [Audio Library guidance](https://support.google.com/youtube/answer/3376882).

The Nokia script contains 46 research claims; two reference entries lack valid
URLs. Its statuses are author assertions, not independent checking. The financial
crisis and studio-test scripts have no structured claim manifest. Government,
museum, company and press sources have different terms; facts and citations must
not be conflated with permission to copy protected prose, photographs or datasets.
No citation was invented or automatically marked fact-checked during this audit.

`fetch_series.py` also consumes BLS unemployment and FHFA house-price data. BLS
allows public-domain statistical reuse with API citation/date/disclaimer conditions;
its documented keyless quota is 25 daily queries, up to ten years and 25 series per
query. Limits apply to the shared caller, not separately to every worker.
[BLS terms](https://www.bls.gov/developers/termsOfService.htm),
[API limits](https://www.bls.gov/developers/api_faqs.htm).
FHFA permits HPI data use and recommends source/index attribution; seals, registered
marks and third-party material remain separate.
[HPI guidance](https://www.fhfa.gov/faqs/hpi),
[website notice](https://www.fhfa.gov/about/fhfa-policies/website-privacy-policy).
The three bundled CSVs have no inspected original retrieval receipts, including
the separately authored Nokia market-share series. They remain pending rather
than gaining a historical download date from their filenames. Future fetches
capture raw-response hashes and the derived CSV hash; charts include dataset
evidence in their production package.

## Implemented engineering controls

`config/provider_compliance.v1.json` separates personal/content/SaaS/automation/
redistribution/customer-sublicensing/modification permissions. Unknown providers
fail closed. Commercial inference/retrieval uses exact provider entries and scoped
review receipts; a prohibited or unknown permission cannot be overridden by a
generic approval checkbox. Registry/receipt changes invalidate affected evidence.

Each production receives `compliance_report.json`, `compliance_report.md` and
`content_provenance.json`. New downloads retain actual timestamps/source hashes;
legacy caches keep missing evidence explicit. Composite graphics retain component
rights. Customer delivery and final approval in the composed service require a
current package bound to the job configuration, export hashes, policy/registry
and supporting reports. Internal preview rendering remains possible; a passing
render/test is not permission to deliver or publish it.

Private expiring reviews bind actor, reason, evidence, context and exact hashes.
They are not customer script fields or legal opinions. Disclosure, model identity,
research and asset checks remain separate. See [provenance policy](CONTENT_PROVENANCE_POLICY.md),
[AI disclosure policy](AI_DISCLOSURE_POLICY.md) and [provider registry](THIRD_PARTY_PROVIDER_REGISTRY.md).

## Resolution priorities and alternatives

1. Resolve the Qwen 3B licence conflict or choose an independently verified
   commercially usable vision checkpoint; benchmark memory/quality before changing
   the current M4 workload. No replacement weights were downloaded by this audit.
2. Review Gemma hosted terms and the exact voice/client grant. Consider an authored
   recording or contracted voice with documented downstream rights when necessary.
3. Obtain explicit stock-provider automation/customer terms, or prioritize
   procedural visuals and individually verified CC0/CC BY items. Optional museum
   alternatives include designated CC0 assets at [The Met](https://www.metmuseum.org/hubs/open-access)
   and [Smithsonian](https://www.si.edu/openaccess/faq); their entire sites are not
   thereby cleared and additional rights can remain.
4. Review proprietary/GPL combinations, codecs/patents and corresponding-source
   duties before conveying software/images. Open font notices and an SBOM are
   useful evidence, not a substitute for those duties.
5. Complete factual/source/voice/music/asset review for each documentary and Shorts
   package, and establish application IP/customer output terms before launch.

Re-run inventory/report commands in the linked policies after dependencies, terms,
model revisions or production inputs change. No paid licences, live subscriptions,
provider approval, legal representation or commercialization clearance were obtained
or implied by this engineering initiative.

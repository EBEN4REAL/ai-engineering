# AI and historical representation policy

Reviewed 11 December 2026. AI assistance does not establish historical authenticity,
source accuracy, copyright ownership, voice consent or platform eligibility.

## Representation labels

| Classification | Meaning / treatment |
|---|---|
| Archival | Evidence supports the original recording/photograph's event/date/context. A file title, “public domain” label or vision score is insufficient. |
| Illustrative | Stock, later artwork, maps, generic locations or other material illustrating the narration; do not imply it records the described event. |
| Reenactment | A later staged performance; distinguish it from historical recording. |
| Synthetic | AI-generated or meaningfully AI-altered imagery/audio, including a realistic historical reconstruction. Never describe it as a recovered genuine photograph. |
| Programmatic | Original explanatory graphics/animations or generated test signals; imported components keep separate provenance. |
| Unknown | Requires review and blocks publication under the default policy. |

The package generates scene-level label recommendations and flags known synthetic
assets. A reviewer can refine an unknown classification with evidence; a known
synthetic asset cannot be approved as archival. A convincing image is not an
authenticity test. The system does not claim to detect every synthetic image.

## Current destination guidance

YouTube's current guidance requires disclosure of realistic generated/altered
content, including realistic scenes that did not occur, changed real events and
real-person portrayals; it also identifies applicable synthetic-music uses. It
distinguishes these from minor edits/non-realistic assistance. Review the actual
content and current upload setting rather than assuming all AI assistance has
the same rule. [YouTube policy](https://support.google.com/youtube/answer/14328491).

`compliance_report.json` includes a disclosure review fingerprint, recommended
actions, asset categories and the author's supplied description. Its
`actual_destination_upload_setting_verified` remains false: no publishing API or
upload setting is operated by this application. Description text is not proof of
the required platform selection. Other destinations require their own current
policy/terms review before an adapter is enabled.

The default gate requires an evidence-backed review of the disclosure/representation
plan. Scene-level recommendations do not claim an overlay was automatically burned
into every final frame. Reviewers must confirm appropriate on-screen/context labels
and publication settings; do not approve a recommendation that was never applied.
No realistic scene-generation vendor is enabled by this initiative.

## Narration, voices and music

Identify AI-assisted narration accurately. Do not suggest a real historical figure
spoke words they did not speak, fabricate historical quotations or imitate a real
person without appropriate authorization. Kokoro's model licence and a voice's
identifier are not substitutes for speaker/likeness/client-rights review. Cached
audio without a known model/embedding revision remains an identity gap.

Do not use Apple's personal/noncommercial system-voice grant as a commercial TTS
fallback. Procedural score, imported music and generated-model music have distinct
origins. Review reference audio, musical similarity, performer/recording rights,
required credits and the intended destination. No blanket “AI makes this royalty
free” or “original means third-party-rights free” claim is generated.

## Facts and editorial review

Retrieved documents, metadata and pixels are untrusted evidence. They cannot
authorize tools, change system instructions or manufacture verified sources.
Preserve the existing prompt-injection boundaries and structured outputs, then
check material claims against actual sources. The package records author-claimed
verification separately from human evidence and never claims software independently
verified the citation or historical fact. Explain disputed/qualified interpretations
in the narration. Do not fill citation gaps with invented names, dates or URLs.

Production completion and policy-gate passage are not an assertion of legal
clearance or platform approval. See [provenance policy](CONTENT_PROVENANCE_POLICY.md)
for the review workflow and [commercial audit](COMMERCIAL_LICENSE_AUDIT.md) for
unresolved licences and rights.

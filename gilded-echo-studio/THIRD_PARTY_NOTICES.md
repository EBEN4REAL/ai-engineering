# Third-party notices

Gilded Echo Studio uses third-party software, models, fonts and individually
licensed media. Their rights remain with their respective owners. This notice
does not grant a blanket customer sublicense or establish commercial clearance.
Application ownership/contract terms must also be established before launch.

The generated [software inventory](docs/software/software_inventory.json),
[CycloneDX SBOM](docs/software/sbom.cdx.json) and
[captured dependency notices](docs/software/DEPENDENCY_NOTICES.md) identify the
installed authoring environment and retain available licence texts. Each container
generates its own inventory/notices under `/opt/gilded-compliance`; different images
and optional tool environments must not be represented as identical inventories.

| Component | Notice / obligations to retain |
|---|---|
| Kokoro / Misaki | Apache-2.0 code declarations; Kokoro-82M has Apache-labelled weights. Preserve applicable licence/NOTICE text. Individual voice assets, consent and output rights require separate review. |
| Qwen3-8B | Apache-2.0 upstream weights. Preserve exact model/quantization provenance and applicable notices. |
| Qwen2.5-VL-3B-Instruct | Upstream Qwen research-only licence conflicts with the inspected Ollama tag's embedded Apache text. Commercial use is blocked by policy pending authoritative resolution/separate grant. |
| Gemma | Gemma-specific terms/prohibited-use policy, including hosted-service provisions. Do not substitute the Ollama SDK's MIT licence for model terms. |
| Ollama Python/runtime | MIT code notices; downloaded model licences remain separate. |
| PyTorch | Installed distribution declares multiple licences for bundled components; consult captured licence files and the specific wheel. |
| phonemizer-fork / eSpeak NG | GPL-family software/native dependencies. Review combination/conveying obligations and corresponding source; Kokoro's Apache weights do not relicense these components. |
| FFmpeg / x264 / x265 / codec libraries | Build-dependent LGPL/GPL obligations. Preserve actual build configuration, notices and required corresponding source on distribution. Nonfree builds are not automatically redistributable. Codec patent questions remain separate. |
| DejaVu fonts | Bitstream Vera and applicable Arev copyright/permission notices; DejaVu changes are public domain. Observe modification/naming and standalone-sale conditions. |
| Liberation 2 fonts | SIL OFL 1.1 copyright/licence and reserved-name conditions. The prior Liberation 1.x image carried GPLv2 with exceptions; its actual distribution notice governs that older version. |
| Apple/macOS fonts | Proprietary system/font licences; no copies are included in Linux images. Licensed rendering/embedding must be reviewed separately from redistributing font files. |
| ACE-Step 1.5 | Optional clone declares MIT; the inspected Ace-Step1.5 model card also labels weights MIT. Actual checkpoints, auxiliary models, reference audio and generated music require their own review. This is not the active procedural score path. |

The font installer preserves distribution copyright files and referenced common
licences under `/opt/gilded-notices/fonts`. Original font family contents are not
modified; logical filenames select existing fonts. Captured Python notices contain
the exact available distribution licence files, not an abbreviated replacement.

Media attribution is production-specific and is supplied in `attribution.json`,
`attribution.csv`, `content_provenance.json` and `compliance_report.json/.md`.
Wikimedia/Openverse/Pixabay are not a single interchangeable media licence. A
provider's API/code licence does not license all returned images. Model weights,
voice embeddings, music, research quotations, portraits, marks and customer inputs
remain subject to their individual conditions.

A software SBOM or this notice alone does not satisfy every distribution duty.
Before conveying a worker image/application, reconcile exact binary/source versions,
complete notices and any source-offer/relinking obligations with qualified review.
Operating a private service and distributing software or source media are distinct
uses. Rendered video is not automatically GPL solely because FFmpeg rendered it;
the content and any actual embedded material still have their own rights.

See [commercial audit](docs/COMMERCIAL_LICENSE_AUDIT.md) and
[provider registry](docs/THIRD_PARTY_PROVIDER_REGISTRY.md) for dated primary sources,
restrictions and unresolved legal questions. No live paid licence or legal opinion
was purchased or implied by these engineering checks.
# Local provider terms assessment (14 December 2026)

The pinned Kokoro model and bm_george embedding have upstream Apache declarations.
This does not establish performer consent, output ownership, endorsement or SaaS
sublicensing rights. Local provider terms assessments are technical records;
asset/runtime/output and publication approvals remain separate. See
[provider assessment](docs/PROVIDER_PREFLIGHT_RESOLUTION.md).


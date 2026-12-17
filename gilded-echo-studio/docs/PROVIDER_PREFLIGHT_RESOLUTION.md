# Provider preflight resolution

Assessment: 14 December 2026, Africa/Lagos.

The Blockbuster/Netflix script completed authoring with **1,704 words**. The next
stop concerned provider terms, not narration length. Current preflight passes for
the selected **local commercial-content preparation** configuration. This is not
legal clearance, publication approval or authorization for a customer SaaS.

## Evidence and scope

| Provider | Assessment | Scope retained |
|---|---|---|
| Qwen3-8B | [Publisher](https://huggingface.co/Qwen/Qwen3-8B) declares Apache-2.0; installed Ollama manifest pinned | Local authoring; factual verification remains outstanding |
| Gemma 3 4B | [Terms](https://gemma.ai/resources/terms/) distinguish compliant use, outputs and model distribution; [use restrictions](https://gemma.ai/resources/prohibited-use/) still apply | Local visual relevance assessment only; no customer-hosted access or redistribution granted |
| Kokoro v1.0 | [Publisher](https://huggingface.co/hexgrad/Kokoro-82M/blob/f3ff3571791e39611d31c381e3a41a3af07b4987/README.md) declares Apache-licensed weights and production use; installed hash matched | Copyright permission for the selected model; native/G2P obligations and output rights remain separate |
| `bm_george` | The [specific embedding](https://huggingface.co/hexgrad/Kokoro-82M/blob/f3ff3571791e39611d31c381e3a41a3af07b4987/voices/bm_george.pt) has the repository's Apache-2.0 declaration and matches the published SHA-256 | Restricted, conditional local narration; no verified performer consent, named-person imitation, endorsement or customer sublicensing |
| Wikimedia | [Commons reuse rules](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia), [API guidance](https://www.mediawiki.org/wiki/API:Etiquette), and [User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:User-Agent_policy) reviewed | Identified, bounded API access; each asset's copyright, attribution and noncopyright rights remain separate |

The earlier voice row conflated an unresolved speaker/output-rights question with
the absence of a declared artifact copyright licence. Only the latter classification
was corrected after inspecting the specific upstream file. The voice remains
`restricted`, with `commercial_content: conditional`; `commercial_saas` and
`customer_sublicensing` remain `unknown`. Other voices and providers were not
automatically approved. Initial audit documents remain dated historical evidence.

The installed Kokoro model SHA-256 is
`496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4`;
the voice SHA-256 is
`f1bc812213dc59774769e5c80004b13eeb79bd78130b11b2d7f934542dab811b`.

## Enforcement

Provider terms assessments are stored privately in
`output/compliance/provider-terms/.gilded_echo/compliance_reviews.json`, backed by
an immutable, hash-bound source assessment. They expire after 30 days and are
labelled `engineering_terms`, with the assistant identified as the technical
reviewer. They do not purport to be human/legal approval or a licence grant.

The local provider store can be configured with `GILDED_ECHO_PROVIDER_REVIEW_ROOT`.
It is reusable only for `commercial_content` provider scopes. It cannot cover
research, assets, voice outputs, runtime rights or SaaS use. Per-production
revocation/expiry takes precedence; changed registry fingerprints, tampered evidence
and changed model/voice identities invalidate admission. Missing artifacts never
trigger an automatic model download.

The local CLI now consistently uses `commercial_content`. Workers retain
`commercial_saas`, which cannot borrow these local-content assessments. Explicit
stronger publication policies are preserved, and personal-use mode cannot bypass
commercial preflight. The saved contact is resolved consistently by both CLI and
preflight without exposing it in reports.

Wikimedia calls include `maxlag`; metered HTTP retries honor numeric and HTTP-date
`Retry-After` values, with interruptible waits and financial checks. No universal
API rate or blanket media-reuse permission is invented.

## Production and publication

```bash
.venv/bin/python preflight.py \
  --script output/productions/generated_scripts/how-blockbuster-lost-everything-to-netflix-6629b76a.json \
  --profile balanced --budget-usd 1.00

.venv/bin/python topic_to_video.py \
  --topic "How Blockbuster Lost Everything to Netflix" \
  --duration 12 \
  --resume how-blockbuster-lost-everything-to-netflix-6629b76a
```

Authoring checkpoints and caches are preserved. No budget is increased. The
completed documentary still needs exact runtime/voice rights evidence, asset
reviews, research verification, disclosure review, quality checks and human
editorial approval. No publication is authorized by these provider assessments.
See [validation evidence](provider_preflight_validation.json) for actual test and
preflight results.

# Content provenance and publication policy

Every production must retain enough evidence to identify its source material and
evaluate the actual customer/destination use. Copyright metadata, image quality,
historical authenticity and commercial approval are separate judgments.

## Asset evidence

New retrieval receipts record the actual UTC retrieval time, downloaded-source
SHA-256, landing/source URL, creator where available, licence/legal-code URL,
credit/rights metadata, current rendition checksum, known transformations and
production/shot/Shorts use. Signed URL credentials are excluded from reports.
Composite graphics retain the imported backdrop as a separate rights component;
calling the composition original does not erase the photograph's rights.

Thumbnail/cover outputs are checked independently. New image derivatives retain
creation time, output/source checksums and transformations, linked to a tracked
production master or input. Their underlying rights and scoped cover review remain
required. Older covers without matching source evidence stay `UNKNOWN`; documentary
approval does not automatically clear unrelated uploaded cover artwork.

`cinematic_v2` and Commons retrieval capture receipts before image conversion;
selected assets carry the evidence into `visuals/picks.json`. Inputs hydrated from
the tenant catalog retain their actual upload time/checksum. Thumbnail inputs are
recorded as additional assets. Runtime records separately identify the model/tag,
available local revision, voice embedding, fonts, encoder build and procedural
score configuration. New response/vision/narration caches retain their producer's
recorded model/voice revision; a later model-tag replacement does not rewrite that
history. Unknown identities remain unknown. Older caches without receipts remain
usable for internal work but cannot prove their model revisions retroactively.
Local manifests do not establish the identity of remote Ollama models.

Chart datasets are separate provenance records with source-response/derived CSV
checksums, requested dates, normalization and configured selection/rebasing.
Bundled CSVs without original receipts stay unresolved. BLS/FHFA attribution and
API conditions apply independently of the application-authored chart animation.

Legacy files do not acquire invented download dates from mtime. Missing receipts,
unknown copyright holders and unclear licence/version fields stay flagged. An
explicit local intake records **when the application imported those bytes**, with
the original remote download date still unknown. It is not a claim that the
original source was downloaded or legally checked on that date.

## Evidence is not approval

New asset records default to `pending_review`. Provider responses, customer
ownership assertions and `license: original` in supplied content cannot create a
trusted commercial review receipt. Review records are private, scoped to exact
fingerprints/context, and include actor, reason, evidence, expiry and a local hash
chain. Content, usage/script, registry, relevant runtime identity or policy changes
require refreshed evidence. Revoking a receipt requires rebuilding/committing the
package; changing the trusted registry immediately invalidates older packages.

The local filesystem owner can administer review evidence. These commands are
trusted operator tooling, not a customer legal-approval API or notarized audit
service. A local database/filesystem administrator can ultimately alter local
state. Full authentication/legal-review UI is deferred.

## Production package and gates

Every worker checkpoint and direct studio run generates:

| File | Contents |
|---|---|
| `compliance_report.json` | Provider conditions, asset attribution, research, music/voice/runtime licensing, disclosure plan, unresolved concerns, restrictions and export/package hashes |
| `compliance_report.md` | Human-readable attribution and the same licensing/research/disclosure concerns |
| `content_provenance.json` | Asset checksums, source/intake history, modifications, production use, classifications and review references |
| `attribution.json/.csv`, research files | Existing credit/fact-check formats remain available; legacy attribution-pattern labels no longer mean commercial approval |

Malformed evidence replaces a stale passing package with a blocking record.
Completed work remains in artifacts or retained scratch if checkpoint transfer
fails. A rendered preview is not permission to deliver or publish it.

`PublicationGate` in the composed control service checks final approval and
customer deliverable access. It verifies production/script identity, current
registry and policy digests, expiry, every deliverable checksum and both supporting
reports. Video, images/thumbnails, captions and publishing deliverables are covered.
Reports remain accessible while delivery is blocked. A boolean final-review request
does not bypass unresolved copyright issues. Bookkeeping-only jobs can complete
without pretending they produced licensed media.

API clients can discover the package at
`GET /productions/{id}/compliance-report`, then use the existing authorized artifact
route. Rights-related denial returns 409 and points to the package. Private
receipts/contracts/checkpoints are not customer download artifacts.

The default [publication policy](../config/publication_policy.v1.json) requires asset,
runtime, research and disclosure review and blocks unknown representation. Exact
provider terms remain binding even if an operator relaxes an optional engineering
check. Unknown/prohibited provider permissions, incompatible licences, missing
evidence and known synthetic-as-archival conflicts do not disappear through a
generic checkbox. The current default does not implement ShareAlike adaptation
delivery or NC/ND adapted-commercial use.

## Research and representation

Source reports retain supplied URLs and claimed statuses without inventing
citations or independent factual verification. Material historical claims need
usable sources and scoped factual/quotation review. Qualified/disputed claims
need an uncertainty note reflected in narration. A genuinely nonfactual test or
design can receive an evidence-backed “no material claims” editorial review;
this does not override unverified/unsourced claims already present.

Assets must be distinguished as archival, illustrative, reenactment, synthetic,
programmatic or unresolved. “Archival” requires support for the actual date/event,
not merely a photographic style or a vision model verdict. Known synthetic content
cannot be reclassified as genuine archive. See [AI_DISCLOSURE_POLICY.md](AI_DISCLOSURE_POLICY.md).

## Local commands

```bash
# Inspect/report existing work; no rendering or inference:
.venv/bin/python -m compliance report --script scripts/rise-and-fall-of-nokia.json --root output/productions/the-rise-and-fall-of-nokia
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json compliance

# Explicit intake of an existing file with real permission evidence:
.venv/bin/python -m compliance register-asset --root PRODUCTION_ROOT --file MEDIA_FILE --provider user-supplied --creator 'RIGHTS_HOLDER' --license custom_permission --evidence-file PRIVATE_PERMISSION_DOCUMENT

# The current JSON report exposes each review_scope/review_fingerprint.
# Record only review actually performed, with evidence retained privately:
.venv/bin/python -m compliance review --root PRODUCTION_ROOT --scope 'EXACT_SCOPE_FROM_REPORT' --actor 'AUTHORIZED_REVIEWER' --reason 'ACTUAL_REVIEW_AND_LIMITATIONS' --evidence 'EVIDENCE_REFERENCE_OR_HASH' --expires-days 30 --representation illustrative
```

Use `--scope provider:PROVIDER_ID` for applicable provider terms. Pending/unknown
permissions must first be resolved with authoritative evidence in the trusted
registry; a receipt alone cannot authorize them. `research`, `disclosure` and
`originals` are explicit review scopes; the originals group covers only the exact
programmatic asset set. Runtime scopes are listed from actual execution records.
`--revoke` records revocation. The command rebuilds the local package after review.
Private grant documents are hashed, not copied into customer reports.

For a durable job whose worker already committed artifacts and removed scratch:

```bash
.venv/bin/python -m compliance checkout-job --state output/control --tenant TENANT --job JOB_ID --workspace output/legal-review/JOB_ID
# Review root: output/legal-review/JOB_ID/production
# Run the report/register-asset/review commands against that root as appropriate.
.venv/bin/python -m compliance commit-job --state output/control --tenant TENANT --job JOB_ID --workspace output/legal-review/JOB_ID
.venv/bin/python -m production resume --state output/control --tenant TENANT JOB_ID --approve
```

Checkout requires a new private directory. Commit requires a stopped job and
unchanged authoring configuration/deliverable bytes. It checkpoints updated evidence
and audits the commit, then the normal approval/financial/entitlement gates still
apply. No paid stage, voice generation or encoding is repeated for a legal review.
These local operations use the current single-host authority; real S3 operations
still require an admitted financial context and are not silently free.

## Customer rights and retention

Customer output terms must preserve third-party restrictions, credit/changes,
platform scope, territory/term and any noncopyright permissions. Do not promise
exclusive ownership, unlimited reuse or sublicensing of underlying stock media,
voices, models or fonts. Keep raw retrieved stock/source media private; only grant
source access where the actual licence/contract and product design support it.
An attribution report is not a licence transfer.

Retain rights evidence and its audit references for an operator-configured legal
retention period, separately from ordinary temporary render caches. The current
artifact retention setting also affects checkpoints: set a sufficient period and
export legally required evidence before expiry. There is no implemented universal
legal-retention schedule or claim that the default 30 days meets every obligation.
Manual filesystem uploads outside the service cannot be prevented by an application
gate; every future automated publishing/delivery adapter must call this boundary.

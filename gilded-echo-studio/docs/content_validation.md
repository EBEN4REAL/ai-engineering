# Content management validation — 11 December 2026

The complete offline suite passed **465 tests in 24.27 seconds** using
`.venv/bin/python -m pytest -q`. [Machine-readable evidence](content_validation.json)
includes actual local job identifiers, image identities and source digests.

Native macOS and Docker Linux ARM64 workers rendered real six-second 1080p
H.264/AAC fixtures and completed the package stage. Verification decoded the
masters successfully and measured matching audio/video timing. Image-only
derivative verification created two distinct covers with matching source/output
hashes and creation receipts while preserving the master bytes. These are
functional fixtures, not documentary quality, throughput or cloud-cost benchmarks.

Both environments retained completed work in `awaiting_approval`, exposed the
compliance reports and denied media delivery/final completion for unresolved rights.
Review checkout/commit and inventory refresh passed after correcting a nested
SQLite writer conflict. Working overlays remain private; reclassifying an existing
unchanged artifact does not require another upload.

The Nokia example is indexed as **one documentary and five Shorts**, all drafts.
There were no exact duplicate masters. Its weekly and monthly calendar exports
contain proposals, with no committed uploads or publication claims:

- [Weekly calendar](../output/content-validation-calendars/week/calendar.md)
- [Monthly calendar](../output/content-validation-calendars/month/calendar.md)

A separate automated synthetic capacity test admitted five documentary slots and
14 Short slots from five documentaries/25 Shorts, retaining 11 Shorts in backlog.
Other tests cover tenant/workspace authorization, standalone editorial requirements,
review invalidation, duplicate suppression, time zones/DST, concurrent reservations,
scheduled-time enforcement, cancellation, upload idempotency, safe/uncertain
retries, scoped OAuth state, credential revocation and publication verification.

API/core/voice-worker ARM64 images built; Compose validation and Python compilation
passed. A real local HTTP API regression retained authentication, signed report
access and bookkeeping-only completion. No paid cloud infrastructure, live account
connection, actual social upload or analytics collection was activated. Fake
platform adapters are explicitly offline tests. Rights and commercial clearance
remain unresolved wherever the production compliance package identifies concerns.

See [usage commands and boundaries](CONTENT_MANAGEMENT.md) and the
[commercial audit](COMMERCIAL_LICENSE_AUDIT.md).

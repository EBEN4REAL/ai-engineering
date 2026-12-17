# Content inventory, calendars and distribution packages

The local CMS shares the production SQLite authority, tenant/workspace membership
checks, private artifact storage and commercial publication gate. It adds no paid
infrastructure, account connection, live billing or automatic social posting.
`content/` uses the Python standard library and existing rendering dependencies.
Executed checks are recorded in [content_validation.md](content_validation.md) and
[content_validation.json](content_validation.json).

## Current behavior

- Each documentary and Short has a stable content ID, parent relationship, exact
  master checksum, source production, covers, subtitle references, metadata,
  editorial status, quality score and evergreen flag.
- Production checkpoints write `publishing_manifest.json` and destination-specific
  `publishing/<item>/<target>/metadata.json` / `UPLOAD.md` files. SaaS workspace
  checkpoints index generated masters into the central inventory as drafts.
- `studio.py ... all` includes the `package` stage. Existing individually selected
  stages remain available. The package stage creates missing covers from video
  frames and converts existing karaoke ASS timing into SRT/VTT sidecars. It does
  not rerender masters, regenerate narration, fetch media or call AI models.
  New covers retain source/checksum/transformation receipts; legacy cover rights
  remain unresolved until supported by evidence and review.
- Long-form packages target YouTube and Facebook. Vertical packages target YouTube
  Shorts, Facebook Reels, Instagram Reels and TikTok. They include authored titles,
  optional title variants, destination overrides, descriptions, hashtags, chapter
  metadata, citations, attribution/disclosure references, cost reports and parent
  relationships. Missing artifacts remain visible rather than fabricated.
- A bundle copies each content item's original master once. All destination
  metadata references that shared file. It never adds a platform watermark or
  removes required attribution. Human review must inspect the supplied master for
  watermarks; this is not an automatic watermark detector/remover.
  Working headers/end-card overlays, review images and source media remain private
  checkpoints; they are not bundled as customer cover exports.
- Import/index and calendar proposals are permitted before editorial/compliance
  resolution. Final export and dispatch require current editorial approval and
  fresh commercial compliance. Durable-job sources also require the production's
  final approval and tenant-scoped deliverable authorization.

The default target is five Shorts per documentary, configurable with
`content_targets.shorts_per_documentary`. Existing authored selections are retained;
the tool does not invent five new narratives when inputs are missing. It reports
the generated count against the target. Exact master duplicates and substantially
overlapping beat selections are reported. The planner avoids repeating identical
master hashes on the same channel.

## Independent Shorts and quality review

Every approved Short requires an explicit standalone hook, enough context to
understand the story and a satisfying conclusion. A CTA or a reference to the full
documentary cannot replace that conclusion. Optional script fields are:

```json
{
  "editorial": {
    "hook": "The actual independently engaging opening",
    "context": "What a viewer needs without watching the documentary",
    "conclusion": "The actual resolution delivered in this Short"
  },
  "platform_metadata": {
    "instagram_reel": {
      "title": "An authored destination-specific title",
      "description": "Authored caption; retain all required credits",
      "hashtags": ["#History"]
    }
  }
}
```

These are editorial inputs, not a claim software measured engagement or historical
truth. Review confirms the actual clip delivers them. Quality scores are human
judgments from 0–100, never invented analytics. Evergreen content receives an
operator-configurable priority boost after its configured backlog age. Published
items are not silently reposted: promotion/revised editions require a new reviewed
content version or explicit destination workflow. Removed Shorts are archived;
changed media/metadata invalidate reviews and cancel future reservations.

## Schedules and capacity

The [example profiles](../config/channel_profiles.v1.json) use `Africa/Lagos`:

| YouTube format | Local preference | Weekly capacity |
|---|---|---|
| Documentary | Monday, Wednesday, Friday, Saturday, Sunday at 21:00 WAT | 5 |
| Shorts | Candidate slots 12:00 and 16:00 daily | Up to 14 |

Five documentaries × five Shorts generate 25 Shorts. At the example YouTube
frequency, **at least 11 new Shorts remain in the weekly backlog** when all 14 slots
are filled. Quality, sibling limits, prior reservations and approval can reduce
actual occupancy. A calendar reports the remaining backlog. It does not increase
posting frequency automatically. Other platforms initially have no configured
schedule; their upload packages are still generated.

Profiles configure IANA time zone, weekdays (`Monday=0`), time slots, daily/weekly
maximums, sibling spacing, evergreen weighting, enablement and a public account
reference. New customers need their own workspace/profile settings; the internal
example is installed only by the trusted `content init` operator command.

All stored slots have explicit UTC and local offsets. Weekly calendars start on
Monday; monthly calendars use the actual month boundary. DST gaps are skipped and
reported; ambiguous local times use the first occurrence (`fold=0`). Transactions
prevent concurrent slot collisions and duplicate content reservations. Past slots
are skipped. JSON, Markdown and ICS are local planning artifacts. None activate a
platform scheduler, and these times carry no engagement guarantee.

## Commands

Run from the repository root; the existing `.venv` needs no new package installation.
These commands are trusted local operator tools, not a replacement for public SaaS
authentication. They never activate publishing.

```bash
# Create/reuse the local tenant workspace and install example profiles.
.venv/bin/python -m content init --state output/content-control

# Create missing covers/sidecars and regenerate metadata/compliance packages.
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json package
# Metadata inspection only, preserving current master bytes:
.venv/bin/python -m content assemble --root output/productions/the-rise-and-fall-of-nokia --script scripts/rise-and-fall-of-nokia.json --no-derivatives

# Index legacy local outputs. This records drafts and does not waive rights.
.venv/bin/python -m content import-local --state output/content-control --root output/productions/the-rise-and-fall-of-nokia --script scripts/rise-and-fall-of-nokia.json
# Index a durable production in its existing state authority instead:
.venv/bin/python -m content import-job --state output/control --tenant TENANT --workspace WORKSPACE_ID --job JOB_ID

.venv/bin/python -m content inventory --state output/content-control
.venv/bin/python -m content channels --state output/content-control

# Use the actual channel ID returned by init/channels. Preview drafts first.
.venv/bin/python -m content calendar --state output/content-control --channel CHANNEL_ID --date 2026-12-14 --period week --include-drafts --out output/calendar-preview
.venv/bin/python -m content calendar --state output/content-control --channel CHANNEL_ID --date 2027-01-01 --period month --include-drafts --out output/january-preview

# Supply evidence of review actually performed; this cannot override compliance.
.venv/bin/python -m content review --state output/content-control --content SHORT_CONTENT_ID --quality 85 --evergreen --hook 'ACTUAL_HOOK' --context 'ACTUAL_CONTEXT' --conclusion 'ACTUAL_CONCLUSION' --watermark-reviewed --approve --reason 'ACTUAL_EDITORIAL_REVIEW'
# Documentary review uses the same command without hook/context/conclusion.

# Reserve approved items; no upload occurs.
.venv/bin/python -m content calendar --state output/content-control --channel CHANNEL_ID --date 2026-12-14 --period week --commit --out output/approved-calendar
.venv/bin/python -m content cancel-slot --state output/content-control --slot SLOT_ID --reason 'ACTUAL_REASON'

# Export a new private upload directory after required reviews/reports exist.
.venv/bin/python -m content export --state output/content-control --content CONTENT_ID --out output/upload-bundles/NEW_DIRECTORY

# Configure/update a profile from an operator-authored JSON file.
.venv/bin/python -m content channel --state output/content-control --profile CHANNEL_PROFILE.json --id CHANNEL_ID

# Record destination-specific approval only after identifying the actual account.
.venv/bin/python -m content publication-plan --state output/content-control --content CONTENT_ID --channel CHANNEL_ID --reason 'ACTUAL_DESTINATION_APPROVAL'
# A real manual upload can be recorded without pretending API verification occurred.
.venv/bin/python -m content record-upload --state output/content-control --publication PUBLICATION_ID --remote-id ACTUAL_PLATFORM_ID --url ACTUAL_PUBLIC_URL --evidence 'ACTUAL_UPLOAD_REFERENCE'
.venv/bin/python -m content history --state output/content-control
.venv/bin/python -m content analytics --state output/content-control --platform youtube
```

Pass `--tenant`, `--subject` and `--workspace` when operating a different authorized
local identity/workspace. The CLI requires an explicit workspace if more than one
exists. Source roots, job internals and credential references are private; inventory
results expose tenant-scoped content metadata. Public API endpoints should call
these services with an authenticated principal, never accept caller-chosen local
filesystem roots or trust CLI admin scopes from customer input.

## Platform, OAuth and analytics boundaries

`content.platforms` defines official `Publisher`, `OAuthProvider`, `CredentialStore`
and `AnalyticsProvider` ports. **No live publisher or analytics adapter is installed.**
There is no browser automation, password-based posting, unofficial API or paid
service fallback. Missing approval/capability/eligibility yields an upload-package
workflow. A destination account reference is required before publication approval.

OAuth state is short-lived, single-use, bound to tenant/subject/channel and uses a
PKCE S256 challenge. A future official adapter must additionally validate registered
redirect URI, issuer/client, consent, scopes, callback, refresh/revocation and
platform app-review requirements. Operator environment bindings resolve credentials
for exact tenant/workspace/channel/account and expiry; token reprs omit secrets.
Revocations persist in SQLite. Renewed bindings need a later explicit authorization
timestamp. No OAuth browser flow or live token exchange is implemented here.

Publication intents bind human approval to exact content and channel revisions.
The approval also binds any reserved calendar time. Dispatch refuses future or
changed slots; cancelling an unsubmitted slot requires fresh publication approval.
Transactional claims prevent two workers uploading the same intent. A receipt only
means accepted/processing. Only separate provider verification can mark publication
verified. Timeout/crash/unknown outcomes remain uncertain; they are not blindly
resubmitted. `DefinitelyNotSubmitted` permits bounded delayed retries. Reconciliation
requires explicit evidence and either a discovered remote ID or confirmation of no
submission; it never fabricates success. A worker crash after claiming leaves work
requiring reconciliation. Maximum attempts are configurable (default three).

Live adapters are disabled by default and must run under the existing financial
admission/metering authority when explicitly installed. They must enforce shared
provider/account quotas, validate media and current account capabilities, and
confirm owner/destination/privacy/disclosure selections before submission. On
format incompatibility, create one approved derivative and reuse it where compatible;
metadata generation alone is not codec/duration eligibility certification.

Current authoritative entry points checked on 11 December 2026:

- [YouTube video upload](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert):
  official authorized media upload. Current documents changed older unverified-project
  restrictions; do not reuse obsolete audit/quota assumptions from old tutorials.
- [Facebook Pages Reels](https://developers.facebook.com/documentation/video-api/guides/reels-publishing):
  Page authorization, permissions, limits and upload/publish stages apply. Personal
  Facebook profiles are outside this interface.
- [Instagram publishing](https://developers.facebook.com/documentation/instagram-platform/content-publishing):
  professional accounts, selected login/permission path and app/account requirements
  must be satisfied. Availability of a consumer account does not establish eligibility.
- [TikTok Direct Post](https://developers.tiktok.com/docs/en/content-posting-api-get-started):
  app approval/user authorization and audit conditions apply. Use
  [post status verification](https://developers.tiktok.com/docs/en/content-posting-api-reference-get-video-status)
  rather than claiming an accepted upload is publicly published.

No account eligibility, application approval, successful live integration or
publication is asserted by these interfaces. Analytics return `available: false`,
`metrics: null` until an authorized adapter supplies actual observations. The port
covers impressions, views, CTR, retention, average duration, subscriber growth,
engagement, returning viewers and format/promotion analysis without inventing data.

## Verification and remaining boundaries

```bash
.venv/bin/python -m pytest -q tests/test_content.py
.venv/bin/python -m pytest -q
.venv/bin/python -m production.smoke --state output/NEW_CONTENT_SMOKE_DIRECTORY --saas --package
docker build --target core -t gilded-echo:core .
docker build --target worker -t gilded-echo:worker .
docker build --target api -t gilded-echo:api .
```

Offline fixtures test relationships, duplicates, rights/tenant boundaries, freshness,
capacity/backlog, time zones/DST, concurrent scheduling, editorial requirements,
single-master packaging, OAuth state/revocation, concurrent publishing claims,
uncertain/safe retries and verification. Fake adapters are explicitly synthetic
tests, not evidence of real publication. Existing source selection/story editing,
platform OAuth onboarding, live endpoint adapters, capability discovery, API quota
configuration and authenticated customer interfaces remain future private-beta
work. The existing single-host SQLite authority is not a multi-region scheduler.

For durable jobs, include `package` in the admitted stage list (the production CLI
default already does). A legal-review checkout is for evidence updates with unchanged
deliverables; it deliberately rejects replacing publishing metadata/media after a
new derivative has been created. Run the admitted package stage or create the proper
new production configuration for that change. Use a new channel profile/ID when
switching to a different actual destination account; retain the old publication
history and its account-bound approvals.

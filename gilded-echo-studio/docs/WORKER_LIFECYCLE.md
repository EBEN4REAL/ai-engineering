# Worker lifecycle and local execution

## Durable lifecycle

```
pending -> queued -> running -> awaiting_approval -> completed
                        |              |
                        +-> paused ----+-> queued (authorized resume)
                        +-> failed ----+-> queued (bounded resume)
                        +-> cancelled ----> queued (explicit resume)
```

Pending configuration is persisted before queue admission. Jobs retain unique IDs,
immutable configuration, project/tenant, environment, budget, progress, stage specs,
attempt/event history, checkpoints, resource usage, manifest and error details.
A worker atomically claims a compatible environment/resource job and receives a
fencing number. Every heartbeat, stage update and completion verifies that fence.
A stale worker cannot commit job state after lease release/recovery.

Progress is a stage-weighted estimate, not an output-time ETA. Numerical shot
progress is parsed from the existing engine; raw logs remain private. Event IDs
support polling after reconnection. Every stage persists its own completion and
resource/checkpoint metadata before the next stage begins.

Cancellation is two-phase: queued/nonrunning jobs stop immediately; running jobs
retain `running` with a desired state until the worker stops its own child process
group, snapshots completed work and acknowledges the transition. Pause follows the
same preservation rule. SIGTERM/SIGINT to the worker requests pause. Unfinished
`.part` files are not published. Completed media, voice beats, model receipts and
render keys are reused after resume.

Generic failures are not automatically retried. Only an explicitly `RetryableError`
with no unresolved financial exposure can queue a bounded retry. Attempts and
backoff survive process restart. Pausing/resuming does not erase attempt history.
Unknown paid submissions never become retryable just because a lease timed out.
Hosted adapters persist submission intent/receipt before a call, pass provider
bounds and idempotency keys, and reconcile via status lookup before returning a
cached response. Missing status information requires authorized reconciliation.

Lease expiry is not automatic requeue. On the same node, recovery first checks
owner/child process identities. A live owner or child prevents takeover. A lost
owner produces `awaiting_approval` and retains financial exposure. Remote PIDs are
never interpreted on the local machine. A remote fleet needs a trusted stop/fencing
confirmation from its provisioner and the central financial authority.

If checkpoint upload fails, the worker does not immediately submit the same upload
a second time. It retains scratch and requires review. A fresh worker hydrates
checksum-verified artifacts; retained local completed files take precedence over
older committed checkpoints. Moving scratch paths requires an audited financial
relocation with no active execution or unresolved exposure. It never resets the
production budget. Uploaded inputs still refresh from the authoritative catalog.

Workers exit after a finite job count or finite idle timeout (at most five minutes,
zero by default). They do not keep a model/GPU daemon running. Scratch is removed
only after successful durable checkpoint commit; private stage logs are retained
as non-customer artifacts. A failed upload is a reason to retain work and reconcile,
not to destroy a customer's completed assets during instance teardown.

## Existing direct CLI

The existing commands still work:

```bash
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json render --profile balanced
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json shorts --profile eco
.venv/bin/python studio.py scripts/rise-and-fall-of-nokia.json cost
```

They remain trusted local authoring tools. Use the control-plane request boundary
for customer input; do not pass an untrusted arbitrary script directly to legacy
helpers. On Linux, install FFmpeg with libass/x264/AAC, espeak-ng, libsndfile and
redistributable fonts, and configure `GILDED_ECHO_FONT_DIR`/subtitle font. The Docker
images perform this setup without copying Mac fonts.

## Local durable jobs, no cloud account

```bash
.venv/bin/python -m production project --state output/control 'My documentary'
# Copy project_id from the JSON result:
.venv/bin/python -m production create --state output/control --project PROJECT_ID --script scripts/rise-and-fall-of-nokia.json --stages voice,visuals,review,render,kit,shorts,qa --profile balanced --idempotency-key my-first-request
# The worker exits after one job or immediately if no work is queued:
GILDED_ECHO_WIKIMEDIA_CONTACT='YOUR_CONTACT' .venv/bin/python -m production work --state output/control --environment local --max-jobs 1 --idle-seconds 0
.venv/bin/python -m production get --state output/control JOB_ID
.venv/bin/python -m production artifacts --state output/control JOB_ID
.venv/bin/python -m production pause --state output/control JOB_ID
.venv/bin/python -m production cancel --state output/control JOB_ID
.venv/bin/python -m production resume --state output/control JOB_ID
# Final human review or a declared stage approval gate:
.venv/bin/python -m production resume --state output/control JOB_ID --approve
```

This local operator CLI deliberately has platform authority. Public API customer
principals must use actual subscription records and injected authentication.
Examples for local subscription administration:

```bash
.venv/bin/python -m production subscription --state output/control --tenant customer1 --budget 1 --monthly-productions 1 --reason 'Configured bounded test entitlement'
.venv/bin/python -m production subscription --state output/control --tenant customer1 --inactive --reason 'Stop new customer compute'
```

The prepared `studio` adapter supports existing stage names. Research/script/
storyboard/transcription/generated-media providers must be registered explicitly
with the control service and worker; requesting an unconfigured provider is refused.
The thumbnail provider requires an authorized `input://` image and a bounded
headline, not a worker filesystem path.

## Reproducible small render

No model or external media request is needed for this test:

```bash
.venv/bin/python -m production.smoke --state output/my-cloud-smoke
```

It creates original synthetic audio, a graphic, captions, a six-second render job,
then executes through the real worker/checkpoint flow and stops at human review.
The output is a functional test, not a documentary quality/cost demonstration.
The state directory is isolated, and failed attempts are not erased.

## Docker builds and local execution

```bash
docker build --target worker -t gilded-echo:worker .
docker build --target core -t gilded-echo:core .
docker build --target api -t gilded-echo:api .
# Optional multi-platform build, where matching dependency wheels are available:
docker buildx build --platform linux/amd64,linux/arm64 --target worker -t YOUR_LOCAL_OR_PRIVATE_TAG .

docker compose build worker
docker compose run --rm worker python -m production project --state /state 'Docker project'
docker compose run --rm worker python -m production list --state /state
# A six-second test, without a model download or API request:
docker compose run --rm worker python -m production.smoke --state /state/smoke --environment docker
```

`core` supports rendering/packaging pre-narrated inputs; `worker` adds CPU Torch and
Kokoro. `api` is lightweight and includes no Torch, Kokoro or FFmpeg. CPU Torch comes
from the official CPU wheel index on both architectures, avoiding CUDA package
pulls on ARM64. Actual model weights/voice resources may need a separately mounted
cache and licence verification before narration. CPU containers do not expose a
Mac's MPS/VideoToolbox. A CUDA GPU worker requires a separate tested image/driver
combination; the supplied CPU image does not pretend to provide CUDA.

The image runs UID/GID 10001, uses an init/subreaper, and stores mutable state under
`/state`. Compose bounds CPU, memory and PIDs, drops capabilities, uses a read-only
root and a temporary filesystem. `.env`, credentials, tool clones, output media and
personal notes are excluded from the build. No credential is a build argument.
Model dependencies precede application COPY layers so code-only rebuilds reuse the
large dependency layers.

Initialize the optional local API token/signing key in its persistent volume:

```bash
docker compose run --rm worker python -c "from pathlib import Path; import secrets,os; p=Path('/state/.secrets'); p.mkdir(mode=0o700,exist_ok=True); [(f.write_text(secrets.token_hex(32)),os.chmod(f,0o600)) for f in (p/'api-token',p/'download-key') if not f.exists()]"
docker compose -f compose.yaml -f compose.api.yaml build api
docker compose -f compose.yaml -f compose.api.yaml up -d api
# Start a bounded worker in the API's PID realm when queued work exists:
docker compose -f compose.yaml -f compose.api.yaml run --rm worker
```

The API binds only `127.0.0.1:8080`. Use the mounted token as an Authorization
header; do not bake it into requests stored as job configuration. This bootstrap
API is for local/operator testing, not public customer authentication. Shut it down
with `docker compose -f compose.yaml -f compose.api.yaml down`; named state remains
unless explicitly removed by its owner. No dashboard or paid resource is started.

## Storage and retention operations

```bash
# Preview expired-cache candidates, then explicitly apply when tenant work is idle:
.venv/bin/python -m production cache-prune --state output/control --tenant local --days 7
.venv/bin/python -m production cache-prune --state output/control --tenant local --days 7 --apply
.venv/bin/python -m production purge --state output/control --tenant local
.venv/bin/python -m production purge --state output/control --tenant local --apply
.venv/bin/python -m production recover --state output/control
```

`ArtifactStore.garbage_collect` removes old unreferenced object versions.
`reconcile_uncertain_upload` requires the database owner plus actor/reason and
creates an audit record. It releases an uncertain storage hold only after owned
object cleanup succeeds, preserving other references. Real S3 maintenance needs
an explicitly admitted financial context with its own API/transfer budget.
Private logs and checkpoints require operator access, not customer artifact URLs.

## API and tests

```bash
.venv/bin/python -m pip install -r requirements-api.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest tests/test_cloud.py tests/test_finance.py -q
```

Core job/storage/provider tests use local files, injected fake SDK clients and
synthetic tariffs. They require no cloud subscription. Optional FastAPI tests run
when that extra is installed. Container validation additionally needs a local
Docker engine. The captured multi-platform smoke results are in
[cloud_validation.json](cloud_validation.json); AMD64 used emulation and was not a
cloud worker benchmark.

For a lean CPU-only test environment, install `requirements-test.txt` in a fresh
Python 3.11 virtual environment (plus the platform FFmpeg/fonts if running media
integration tests). It intentionally does not install Torch, CUDA or model weights.
The full production requirements remain available for the existing authoring setup.

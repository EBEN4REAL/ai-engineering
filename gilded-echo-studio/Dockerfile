# syntax=docker/dockerfile:1
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime-deps
ARG TARGETARCH
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    GILDED_ECHO_ENCODER=software GILDED_ECHO_TTS_DEVICE=cpu \
    GILDED_ECHO_FONT_DIR=/opt/gilded-fonts GILDED_ECHO_SUBTITLE_FONT="DejaVu Sans" \
    GILDED_ECHO_PROFILE=balanced GILDED_ECHO_FINANCE_DB=/state/finance/ledger.sqlite3 \
    GILDED_ECHO_CACHE_ROOT=/state/cache HF_HOME=/state/model-cache
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libsndfile1 espeak-ng fonts-dejavu-core fonts-liberation2 fontconfig ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-worker.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-worker.txt -r requirements-cloud.txt
COPY docker/install_fonts.py /tmp/install_fonts.py
RUN python /tmp/install_fonts.py && rm /tmp/install_fonts.py \
    && groupadd --gid 10001 gilded && useradd --uid 10001 --gid 10001 --create-home gilded \
    && mkdir -p /state /work && chown gilded:gilded /state /work
# Keep model dependencies before application COPY so code edits reuse heavy layers.
FROM runtime-deps AS voice-deps
USER root
RUN pip install --no-cache-dir torch==2.15.0+cpu --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir kokoro==0.9.4

FROM python:${PYTHON_VERSION}-slim-bookworm AS api-deps
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GILDED_ECHO_FINANCE_DB=/state/finance/ledger.sqlite3
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends procps tini ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 gilded && useradd --uid 10001 --gid 10001 --create-home gilded \
    && mkdir -p /state && chown gilded:gilded /state
COPY requirements-api.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-api.txt -r requirements-cloud.txt

FROM runtime-deps AS core
RUN apt-get update && apt-get install -y --no-install-recommends procps && rm -rf /var/lib/apt/lists/*
COPY --chown=gilded:gilded studio.py encoding.py errors.py graphics.py lifecycle.py manifests.py monitor.py settings.py score.py qa.py usage.py finance.py cinematic_v2.py make_thumbnail.py make_short_thumbnail.py asset_cache.py inference.py media_process.py doctor.py ./
COPY --chown=gilded:gilded production ./production
COPY --chown=gilded:gilded compliance ./compliance
COPY --chown=gilded:gilded content ./content
COPY --chown=gilded:gilded preflight.py production_benchmark.py ./
COPY --chown=gilded:gilded THIRD_PARTY_NOTICES.md ./
COPY --chown=gilded:gilded costs ./costs
COPY --chown=gilded:gilded src ./src
COPY --chown=gilded:gilded config ./config
COPY --chown=gilded:gilded data ./data
RUN python -m compliance inventory --out /opt/gilded-compliance && chmod -R a+rX /opt/gilded-compliance
USER gilded
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "-m", "production", "work", "--state", "/state", "--environment", "docker", "--idle-seconds", "0", "--max-jobs", "1"]

FROM voice-deps AS worker
RUN apt-get update && apt-get install -y --no-install-recommends procps && rm -rf /var/lib/apt/lists/*
COPY --chown=gilded:gilded studio.py encoding.py errors.py graphics.py lifecycle.py manifests.py monitor.py settings.py score.py qa.py usage.py finance.py cinematic_v2.py make_thumbnail.py make_short_thumbnail.py asset_cache.py inference.py media_process.py doctor.py ./
COPY --chown=gilded:gilded production ./production
COPY --chown=gilded:gilded compliance ./compliance
COPY --chown=gilded:gilded content ./content
COPY --chown=gilded:gilded preflight.py production_benchmark.py ./
COPY --chown=gilded:gilded THIRD_PARTY_NOTICES.md ./
COPY --chown=gilded:gilded costs ./costs
COPY --chown=gilded:gilded src ./src
COPY --chown=gilded:gilded config ./config
COPY --chown=gilded:gilded data ./data
RUN python -m compliance inventory --out /opt/gilded-compliance && chmod -R a+rX /opt/gilded-compliance
USER gilded
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "-m", "production", "work", "--state", "/state", "--environment", "docker", "--idle-seconds", "0", "--max-jobs", "1"]

FROM api-deps AS api
COPY --chown=gilded:gilded settings.py errors.py ./
COPY --chown=gilded:gilded production ./production
COPY --chown=gilded:gilded compliance ./compliance
COPY --chown=gilded:gilded content ./content
COPY --chown=gilded:gilded THIRD_PARTY_NOTICES.md ./
COPY --chown=gilded:gilded costs ./costs
COPY --chown=gilded:gilded config ./config
RUN python -m compliance inventory --out /opt/gilded-compliance && chmod -R a+rX /opt/gilded-compliance
USER gilded
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
ENV GILDED_ECHO_CONTROL_STATE=/state
CMD ["uvicorn", "production.api:local_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]

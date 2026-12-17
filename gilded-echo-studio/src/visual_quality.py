"""Local vision checks for candidate pictures (Ollama, gemma3:4b by default).

Each model call takes about 10-15 s and keeps several GB of memory busy, so the evaluator avoids calls it does not
need:

1. Cheap deterministic checks first (resolution, flat or single-colour images): no model call.
2. A persistent cache of verdicts, keyed by a digest of the image bytes, the model, the prompt version, the narration
   and the query. Re-running visuals, or the same picture judged for the same line in another run, costs nothing.
   No machine-specific data (paths, hosts) goes into keys or entries.
3. Near-duplicate reuse within one shot: a picture whose perceptual hash is within a few bits of one already judged
   for the same narration and query (a resized or re-encoded copy from another provider) reuses that verdict.
4. The Ollama client is created on first use, and release() unloads the model when a stage is done with it, instead
   of leaving several GB resident for the keep-alive period.

stats counts calls, cache hits, deterministic rejections and duplicate reuses for the production log.
"""
from __future__ import annotations

from costs import runtime as financial
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageStat
from pydantic import BaseModel, Field

PROMPT_VERSION = 2            # untrusted image/text evidence policy added
DUPLICATE_BITS = 4            # dHash distance (of 64 bits) treated as the same picture


class VisualAssessment(BaseModel):

    description: str

    relevance_score: int = Field(ge=0, le=100)

    quality_score: int = Field(ge=0, le=100)

    contains_people: bool

    is_texture_or_background: bool

    is_book_cover: bool

    is_historically_appropriate: bool

    reason: str


PROMPT = """
You are a strict visual quality reviewer
for a professional historical documentary.

Narration context:
{narration}

Expected visual:
{query}

Inspect the supplied image itself.

Evaluate whether it meaningfully illustrates
the narration and expected visual.

Reject:
- Plain backgrounds
- Fabric textures
- Blank images
- Book covers
- Unrelated modern photographs
- Decorative patterns
- Irrelevant documents
- Historically inappropriate subjects

Historical paintings, maps, portraits,
artifacts and archaeological photographs
are acceptable when relevant.

Do not assume an image is relevant simply
because of its filename.

Score relevance and visual quality from
0 to 100.

If historical relevance is uncertain,
report that uncertainty.

Be brief: keep "description" and "reason"
to at most 15 words each.

Return structured JSON matching:
{schema}
"""


def file_digest(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            sha.update(block)
    return sha.hexdigest()


def dhash(image: Image.Image) -> int:
    """64-bit difference hash: survives resizing and recompression, changes with the picture's content."""
    small = np.asarray(image.convert('L').resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = 0
    for brighter in (small[:, :-1] > small[:, 1:]).flatten():
        bits = (bits << 1) | int(brighter)
    return bits


def rejected(reason: str) -> VisualAssessment:
    return VisualAssessment(description='Rejected by basic checks', relevance_score=0, quality_score=0,
                            contains_people=False, is_texture_or_background=True, is_book_cover=False,
                            is_historically_appropriate=False, reason=reason)


class VisualQualityEvaluator:

    def __init__(self, model: str | None = None, host: str | None = None, cache_dir: Path | None = None,
                 keep_alive: str | None = None, client=None):
        import settings
        config = settings.get()
        self.model = model or config.vision_model
        self.host = host or config.ollama_host
        self.cache_dir = Path(cache_dir) if cache_dir else config.cache_root / 'vision'
        self._keep_alive = keep_alive
        self._client = client
        self._needs_release = False
        self._recent: list[tuple[int, str, VisualAssessment, str | None]] = []
        self.stats = dict(model_calls=0, model_seconds=0.0, cache_hits=0, duplicate_hits=0, basic_rejections=0)

    # ---- model access ---------------------------------------------------------------------------------------------

    @property
    def client(self):
        if self._client is None:
            import ollama
            self._client = ollama.Client(host=self.host, timeout=300)
        return self._client

    @property
    def keep_alive(self) -> str:
        if self._keep_alive is None:
            import settings
            self._keep_alive = settings.resources().vision_keep_alive
        return self._keep_alive

    def release(self) -> bool:
        """Unload the model now (only if this evaluator used it). Returns whether an unload was requested."""
        if self._client is None or not self._needs_release:
            return False
        try:
            from inference import local_slot
            with local_slot():
                self._client.generate(model=self.model, keep_alive=0)
                self._needs_release = False
            return True
        except Exception:                      # the server may already be gone; unloading is only a courtesy
            return False

    # ---- deterministic checks -------------------------------------------------------------------------------------

    def basic_quality_check(self, image_path: Path) -> tuple[bool, str]:
        with Image.open(image_path) as source:
            image = source.convert("RGB")
        return self._basic(image)

    @staticmethod
    def _basic(image: Image.Image) -> tuple[bool, str]:
        width, height = image.size
        if width < 640 or height < 360:
            return False, "Image resolution too low"
        sample = image.resize((128, 128))
        statistics = ImageStat.Stat(sample)
        if sum(statistics.stddev) / 3 < 10:
            return False, "Nearly uniform image"
        red, green, blue = np.asarray(sample, dtype=np.float32).transpose(2, 0, 1)
        red_pixels = int(((red > 1.8 * green) & (red > 1.8 * blue) & (red > 60)).sum())
        if red_pixels / (128 * 128) > 0.85:
            return False, "Excessively red image"
        return True, "Basic checks passed"

    # ---- cache ----------------------------------------------------------------------------------------------------

    def _key(self, image_sha: str, narration: str, query: str) -> str:
        blob = json.dumps([PROMPT_VERSION, self.model, image_sha, narration, query])
        return hashlib.sha256(blob.encode()).hexdigest()

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f'{key}.json'

    def _load(self, key: str) -> VisualAssessment | None:
        try:
            entry = json.loads(self._cache_path(key).read_text())
            assessment = VisualAssessment.model_validate(entry['assessment'])
            from compliance.provenance import runtime_use
            from compliance.registry import provider_id
            runtime_use('model',self.model,provider_id=provider_id(self.model),revision=entry.get('model_revision'))
            return assessment
        except (OSError, ValueError, KeyError):
            return None

    def _store(self, key: str, assessment: VisualAssessment, seconds: float, revision=None) -> None:
        path = self._cache_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f'.{os.getpid()}.part')
        part.write_text(json.dumps(dict(model=self.model, model_revision=revision, prompt_version=PROMPT_VERSION, seconds=round(seconds, 2),
                                        assessment=assessment.model_dump())))
        part.replace(path)

    # ---- evaluation -----------------------------------------------------------------------------------------------

    def evaluate(self, image_path: Path, narration: str, search_query: str) -> VisualAssessment:
        from inference import local_slot
        financial.check()
        with local_slot():
            return self._evaluate(image_path, narration, search_query)

    def _evaluate(self, image_path: Path, narration: str, search_query: str) -> VisualAssessment:
        from compliance.registry import check_model,provider_id
        from compliance.provenance import runtime_use,model_revision
        from production.security import UNTRUSTED_CONTENT_POLICY, evidence
        image_path = Path(image_path)
        with Image.open(image_path) as source:
            image = source.convert("RGB")
        valid, reason = self._basic(image)
        if not valid:
            self.stats['basic_rejections'] += 1
            return rejected(reason)
        check_model(self.model)
        key = self._key(file_digest(image_path), narration, search_query)
        cached = self._load(key)
        if cached is not None:
            self.stats['cache_hits'] += 1
            financial.cache_hit(f'ollama/{self.model}','vision',{'vision_requests':1})
            return cached
        context = hashlib.sha256(json.dumps([narration, search_query]).encode()).hexdigest()
        fingerprint = dhash(image)
        for seen, seen_context, verdict, revision in self._recent:
            if seen_context == context and bin(seen ^ fingerprint).count('1') <= DUPLICATE_BITS:
                self.stats['duplicate_hits'] += 1
                financial.cache_hit(f'ollama/{self.model}','vision',{'vision_requests':1})
                runtime_use('model',self.model,provider_id=provider_id(self.model),revision=revision)
                return verdict
        started = time.time()
        revision = model_revision(self.model,host=self.host)
        with financial.operation(f'ollama/{self.model}','vision',{'vision_requests':1,'input_tokens':4096,'output_tokens':512},
                                 billing=financial.ai_billing(),
                                 metadata={'model':self.model}) as usage:
            self.stats['model_calls'] += 1
            self._needs_release = True
            response = self.client.chat(
                model=self.model,
                messages=[{"role": "system", "content": UNTRUSTED_CONTENT_POLICY}, {"role": "user",
                           "content": PROMPT.format(narration=evidence(narration), query=evidence(search_query),
                                                    schema=json.dumps(VisualAssessment.model_json_schema())),
                           "images": [str(image_path.resolve())]}],
                format=VisualAssessment.model_json_schema(),
                options={"temperature": 0, "num_ctx": 4096, "num_predict": 512},
                keep_alive=self.keep_alive,
            )
            used, basis = financial.token_usage(response,4096,512)
            usage.record(dict(used,vision_requests=1),token_basis=basis)

            assessment = VisualAssessment.model_validate_json(response.message.content)
            revision = revision if model_revision(self.model,host=self.host)==revision else None
            runtime_use('model',self.model,provider_id=provider_id(self.model),revision=revision)
            seconds = time.time() - started
            self.stats['model_seconds'] = round(self.stats['model_seconds'] + seconds, 1)
            self._store(key, assessment, seconds, revision)
            self._recent = [*self._recent[-63:], (fingerprint, context, assessment, revision)]
            return assessment

    @staticmethod
    def is_acceptable(assessment: VisualAssessment) -> bool:
        # Hard rejection criteria
        if assessment.is_texture_or_background:
            return False
        if assessment.is_book_cover:
            return False
        # Minimum acceptable visual quality
        if assessment.quality_score < 45:
            return False
        # Strong historical relevance
        if assessment.relevance_score >= 70:
            return True
        # Moderate relevance with historical suitability
        return assessment.relevance_score >= 55 and assessment.is_historically_appropriate

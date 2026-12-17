"""Runtime configuration for Gilded Echo Studio: paths, external tools, fonts, devices, secrets, performance profiles
and cost rates.

Every value has a default that works on the founder's MacBook, and every value can be overridden with an environment
variable, so the same code can run on another machine or a future cloud worker unchanged.

  GILDED_ECHO_PROFILE         eco | balanced | performance       (default: balanced; see PROFILES below)
                              (legacy reproduces the pre-optimization renderer, reference renders losslessly:
                              both exist for benchmarks and rollback)
  GILDED_ECHO_EXPORT_QUALITY  professional | high | draft        (default: professional 1080p)
  GILDED_ECHO_ENCODER         auto | hardware | software         (default: auto = hardware when the profile allows
                                                                  it and a working hardware encoder exists)
  GILDED_ECHO_FINAL_CODEC     hevc | h264                        (hardware exports; software exports are H.264)
  GILDED_ECHO_WORKERS         shot clips rendered at the same time (overrides the profile)
  GILDED_ECHO_THREADS         threads per render job for drawing, encoding and filtering (overrides the profile)
  GILDED_ECHO_FFMPEG_TIMEOUT_FACTOR  an ffmpeg call may take this many times its media length (default 20) before
                              it is stopped; never less than 10 minutes
  GILDED_ECHO_OUTPUT_ROOT     where productions are written      (default: <project>/output/productions)
  GILDED_ECHO_CACHE_ROOT      caches shared by productions, e.g. vision assessments (default: <project>/output/cache)
  GILDED_ECHO_FFMPEG_DIR      folder holding ffmpeg and ffprobe  (default: Homebrew's ffmpeg-full if installed,
                                                                  otherwise whatever is on PATH)
  GILDED_ECHO_TTS_DEVICE      auto | mps | cuda | cpu            (default: auto)
  GILDED_ECHO_VISION_MODEL    Ollama model that scores search candidates (default: gemma3:4b)
  GILDED_ECHO_OLLAMA_HOST     (default: http://127.0.0.1:11434)
  GILDED_ECHO_MAX_VISION_EVALS  vision-model checks allowed per shot in search fallback (default: 16)
  GILDED_ECHO_FONT_DIR        folder of replacement fonts named after the logical names in FONTS, e.g.
                              heavy.ttf, serif.otf (default: none; macOS system fonts are used)
  GILDED_ECHO_SUBTITLE_FONT   font family for burned-in long-form subtitles (default: Arial)
  Legacy usage-report scenarios only (not financial admission; use config/pricing.v1.json for costs):
  GILDED_ECHO_COST_PER_MACHINE_HOUR  price of one hour of a worker like the one that produced the timings
  GILDED_ECHO_COST_PER_GB_MONTH      price of keeping one GB stored for a month
                              (both optional; without them the usage report shows measurements, not money)

Secrets (API keys) are never stored on Settings, so printing or logging a Settings object is safe. They are
read on demand with secret(), from the environment first and then from the project's .env file.
"""
from __future__ import annotations

import math
import functools
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parent
HOMEBREW_FFMPEG_FULL = Path('/opt/homebrew/opt/ffmpeg-full/bin')   # the build with libass (burned-in subtitles)
DEVICES = ('auto', 'mps', 'cuda', 'cpu')
PUBLIC_PROFILES = ('eco', 'balanced', 'performance')
PROFILE_NAMES = PUBLIC_PROFILES + ('legacy', 'reference')
EXPORT_QUALITIES = ('professional', 'high', 'draft')
ENCODER_PREFERENCES = ('auto', 'hardware', 'software')
FINAL_CODECS = ('hevc', 'h264')

_MAC = '/System/Library/Fonts'
# Logical font name -> (macOS system font file, face index inside a .ttc collection).
# Apple's system fonts are licensed for use on Macs; a Linux or cloud worker must not copy them. Such a worker sets
# GILDED_ECHO_FONT_DIR to a folder of openly licensed fonts named <logical name>.ttf/.otf/.ttc instead.
FONTS: dict[str, tuple[str, int]] = {
    'heavy': (f'{_MAC}/Avenir Next.ttc', 8),
    'bold': (f'{_MAC}/Avenir Next.ttc', 0),
    'demi': (f'{_MAC}/Avenir Next.ttc', 2),
    'medium': (f'{_MAC}/Avenir Next.ttc', 5),
    'regular': (f'{_MAC}/Avenir Next.ttc', 7),
    'light': (f'{_MAC}/Avenir Next.ttc', 10),
    'serif': (f'{_MAC}/Optima.ttc', 0),
    'serif_bold': (f'{_MAC}/Optima.ttc', 1),
    'quote': (f'{_MAC}/Supplemental/Baskerville.ttc', 2),
    'quote_mark': (f'{_MAC}/Supplemental/Baskerville.ttc', 1),
    'ui': (f'{_MAC}/Supplemental/Arial.ttf', 0),                # review and QA contact sheets
    'ui_bold': (f'{_MAC}/Supplemental/Arial Bold.ttf', 0),
    'impact': (f'{_MAC}/Supplemental/Impact.ttf', 0),           # long-form thumbnails
}


class ConfigError(ValueError):
    """A configuration value is present but unusable."""


@dataclass(frozen=True)
class Resources:
    """How much of the machine a production may use: the resolved performance profile."""
    profile: str
    render_jobs: int           # shot clips rendered at the same time (separate processes when more than one)
    frame_threads: int         # threads drawing frames inside one render job (Pillow releases the GIL)
    encoder_threads: int       # -threads for software encoders (0: the encoder decides)
    filter_threads: int        # -filter_threads / -filter_complex_threads (0: ffmpeg decides)
    chapter_jobs: int          # chapters assembled at the same time
    qa_workers: int            # frames grabbed in parallel by QA
    hardware: bool             # use hardware video encoders and decoders when they work
    nice: int                  # added scheduling niceness for this process and its children (0: normal priority)
    min_free_memory_gb: float  # a new render job waits while less memory than this is available
    vision_keep_alive: str     # how long Ollama keeps the vision model loaded between calls


@dataclass(frozen=True)
class Settings:
    project_root: Path
    output_root: Path
    cache_root: Path
    ffmpeg: str
    ffprobe: str
    tts_device: str                 # as configured: 'auto' is resolved by resolve_device() when a model loads
    profile: str
    export_quality: str
    encoder: str
    final_codec: str
    workers: int | None             # explicit override of the profile's render_jobs
    threads: int | None             # explicit override of the profile's threads
    ffmpeg_timeout_factor: float
    vision_model: str
    ollama_host: str
    max_vision_evals: int
    font_dir: Path | None
    subtitle_font: str
    cost_per_machine_hour: float | None
    cost_per_gb_month: float | None
    encoder_threads: int | None = None
    filter_threads: int | None = None


def _number(environ: Mapping[str, str], name: str, kind, minimum):
    raw = environ.get(name, '').strip()
    if not raw:
        return None
    try:
        value = kind(raw)
    except ValueError:
        raise ConfigError(f'{name} must be a number, got {raw!r}') from None
    if not math.isfinite(value) or value < minimum:
        raise ConfigError(f'{name} must be at least {minimum}, got {value}')
    return value


def _choice(environ: Mapping[str, str], name: str, allowed: tuple[str, ...], default: str) -> str:
    value = environ.get(name, '').strip().lower() or default
    if value not in allowed:
        raise ConfigError(f'{name} must be one of {", ".join(allowed)}, got {value!r}')
    return value


def find_tool(name: str, environ: Mapping[str, str]) -> str:
    """Full path of ffmpeg/ffprobe. An explicit GILDED_ECHO_FFMPEG_DIR wins (even if wrong, so a typo is reported
    by the doctor instead of silently using another build); then Homebrew's ffmpeg-full, which has the subtitles
    filter the plain Homebrew ffmpeg lacks; then PATH."""
    folder = environ.get('GILDED_ECHO_FFMPEG_DIR', '').strip()
    if folder:
        return str(Path(folder).expanduser() / name)
    full = HOMEBREW_FFMPEG_FULL / name
    if full.is_file() and os.access(full, os.X_OK):
        return str(full)
    return shutil.which(name, path=environ.get('PATH')) or name


def load(environ: Mapping[str, str] | None = None) -> Settings:
    environ = os.environ if environ is None else environ
    output = environ.get('GILDED_ECHO_OUTPUT_ROOT', '').strip()
    cache = environ.get('GILDED_ECHO_CACHE_ROOT', '').strip()
    fonts = environ.get('GILDED_ECHO_FONT_DIR', '').strip()
    return Settings(
        project_root=PROJECT_ROOT,
        output_root=Path(output).expanduser().resolve() if output else PROJECT_ROOT / 'output' / 'productions',
        cache_root=Path(cache).expanduser().resolve() if cache else PROJECT_ROOT / 'output' / 'cache',
        ffmpeg=find_tool('ffmpeg', environ),
        ffprobe=find_tool('ffprobe', environ),
        tts_device=_choice(environ, 'GILDED_ECHO_TTS_DEVICE', DEVICES, 'auto'),
        profile=_choice(environ, 'GILDED_ECHO_PROFILE', PROFILE_NAMES, 'balanced'),
        export_quality=_choice(environ, 'GILDED_ECHO_EXPORT_QUALITY', EXPORT_QUALITIES, 'professional'),
        encoder=_choice(environ, 'GILDED_ECHO_ENCODER', ENCODER_PREFERENCES, 'auto'),
        final_codec=_choice(environ, 'GILDED_ECHO_FINAL_CODEC', FINAL_CODECS, 'hevc'),
        workers=_number(environ, 'GILDED_ECHO_WORKERS', int, 1),
        threads=_number(environ, 'GILDED_ECHO_THREADS', int, 1),
        ffmpeg_timeout_factor=_number(environ, 'GILDED_ECHO_FFMPEG_TIMEOUT_FACTOR', float, 1) or 20.0,
        vision_model=environ.get('GILDED_ECHO_VISION_MODEL', '').strip() or 'gemma3:4b',
        ollama_host=environ.get('GILDED_ECHO_OLLAMA_HOST', '').strip() or 'http://127.0.0.1:11434',
        max_vision_evals=_number(environ, 'GILDED_ECHO_MAX_VISION_EVALS', int, 1) or 16,
        font_dir=Path(fonts).expanduser() if fonts else None,
        subtitle_font=environ.get('GILDED_ECHO_SUBTITLE_FONT', '').strip() or 'Arial',
        cost_per_machine_hour=_number(environ, 'GILDED_ECHO_COST_PER_MACHINE_HOUR', float, 0),
        cost_per_gb_month=_number(environ, 'GILDED_ECHO_COST_PER_GB_MONTH', float, 0),
        encoder_threads=_number(environ, 'GILDED_ECHO_ENCODER_THREADS', int, 1),
        filter_threads=_number(environ, 'GILDED_ECHO_FILTER_THREADS', int, 1),
    )


@functools.lru_cache(maxsize=1)
def get() -> Settings:
    """The settings of this process (read once from the environment)."""
    return load()


def total_memory_gb() -> float | None:
    try:
        return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2 ** 30
    except (ValueError, OSError, AttributeError):
        return None


def resources(config: Settings | None = None, cores: int | None = None, memory_gb: float | None = None) -> Resources:
    """The performance profile resolved for this machine (cores and memory), with explicit overrides applied.

    eco          one render job drawing on 2 threads, hardware encoding, lower scheduling priority: cool and quiet.
    balanced     one render job drawing on 4 threads, hardware encoding (the default).
    performance  several render jobs sized to the cores and memory, hardware encoding: shortest wall-clock time.
    legacy       the renderer as it was before the performance work (5 processes, x264 everywhere, a full final pass).
    reference    lossless encoding at every step, for measuring quality in benchmarks.
    """
    config = config or get()
    cores = cores or os.cpu_count() or 4
    memory_gb = memory_gb or total_memory_gb() or 16.0
    name = config.profile
    if name == 'eco':
        plan = Resources(name, 1, 2, 2, 2, 1, 2, True, 10, 3.0, '1m')
    elif name == 'balanced':
        plan = Resources(name, 1, 4, 4, 4, 1, 4, True, 0, 2.0, '5m')
    elif name == 'performance':
        jobs = max(1, min(4, cores // 4, int(memory_gb // 6)))
        threads = max(2, (cores - jobs) // jobs)
        plan = Resources(name, jobs, threads, threads, threads, min(2, jobs), max(2, min(8, cores // 2)), True, 0, 1.5, '10m')
    elif name == 'legacy':
        plan = Resources(name, 5, 1, 0, 0, 1, 6, False, 0, 0.0, '5m')
    else:                                                            # reference
        jobs = max(1, min(4, cores // 4, int(memory_gb // 6)))
        plan = Resources(name, jobs, max(2, (cores - jobs) // jobs), 0, 0, 2, max(2, min(8, cores // 2)), False, 0,
                         1.5, '5m')
    if config.workers:
        plan = replace(plan, render_jobs=config.workers)
    if config.threads:
        plan = replace(plan, frame_threads=config.threads, encoder_threads=config.threads,
                       filter_threads=config.threads)
    if config.encoder_threads:
        plan = replace(plan, encoder_threads=config.encoder_threads)
    if config.filter_threads:
        plan = replace(plan, filter_threads=config.filter_threads)
    return plan


def ffmpeg_timeout(media_seconds: float, config: Settings | None = None) -> float:
    """Longest an ffmpeg call may run before it is stopped as hung: a multiple of its media length, at least 10 min."""
    config = config or get()
    return max(600.0, config.ffmpeg_timeout_factor * max(media_seconds, 0.0))


def resolve_device(requested: str) -> str:
    """'auto' picks Apple's GPU (mps), then CUDA, then the CPU. Torch is imported only when a model loads."""
    if requested != 'auto':
        return requested
    try:
        import torch
    except ImportError:
        return 'cpu'
    if torch.backends.mps.is_available():
        return 'mps'
    if torch.cuda.is_available():
        return 'cuda'
    return 'cpu'


def font_file(name: str, settings: Settings | None = None) -> tuple[str, int]:
    """(path, face index) for a logical font: a replacement in the font folder if one exists, else the macOS file."""
    settings = settings or get()
    if name not in FONTS:
        raise KeyError(f'unknown font {name!r}; known: {", ".join(FONTS)}')
    if settings.font_dir:
        for ext in ('.ttf', '.otf', '.ttc'):
            candidate = settings.font_dir / f'{name}{ext}'
            if candidate.is_file():
                return str(candidate), 0
    return FONTS[name]


def secret(name: str, environ: Mapping[str, str] | None = None, env_file: Path | None = None) -> str:
    """A secret from the environment, else from the project's .env file ('' when absent). Never log the result."""
    environ = os.environ if environ is None else environ
    value = environ.get(name, '').strip()
    if value:
        return value
    env_file = env_file or PROJECT_ROOT / '.env'
    if env_file.is_file():
        pattern = re.compile(rf'^\s*(?:export\s+)?{re.escape(name)}\s*=\s*(.*?)\s*$')
        for line in env_file.read_text().splitlines():
            match = pattern.match(line)
            if match:
                return match[1].strip('"\'')
    return ''

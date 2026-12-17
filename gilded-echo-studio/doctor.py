"""Preflight checks: is this machine (or a future cloud worker) able to produce a documentary?

Usage: python doctor.py            prints every check; exit code 1 if any check fails

Checks: Python version, ffmpeg/ffprobe and the filters and encoders the pipeline uses (the plain Homebrew ffmpeg lacks
the subtitles filter needed for burned-in captions), the performance profile and the video encoders it will use
(a hardware encoder is used only if a test encode succeeds), fonts, the Kokoro voice, the Pixabay key (present or
not; never printed), free disk space, memory, a writable output folder, and the optional local Ollama server.

render and shorts call require_ffmpeg() first, so a missing filter fails in seconds rather than at the final mux
after an hour of rendering.
"""
from __future__ import annotations

import functools
import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import settings
from errors import ProductionError

# Every ffmpeg filter and encoder studio.py, graphics.py and qa.py invoke.
FILTERS = ('subtitles', 'xfade', 'fade', 'afade', 'amix', 'sidechaincompress', 'loudnorm', 'ebur128', 'aresample',
           'aformat', 'asplit', 'adelay', 'volume', 'overlay', 'scale', 'crop', 'pad', 'tpad', 'fps', 'gblur',
           'colorchannelmixer', 'setpts', 'setsar', 'format', 'split')
ENCODERS = ('libx264', 'aac')
DISK_NEEDED_GB = 30          # the Nokia production peaked at 15 GB (12 GB of render cache): leave room for two
MEMORY_WARN_GB = 16

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class Check:
    name: str
    status: str              # ok | warn | fail
    detail: str


def ffmpeg_capabilities(ffmpeg: str, run: Runner = subprocess.run) -> tuple[set[str], set[str]]:
    """(filters, encoders) the given ffmpeg build offers."""
    def names(flag: str) -> set[str]:
        out = run([ffmpeg, '-hide_banner', flag], capture_output=True, text=True, check=True, timeout=30).stdout
        lines = out.splitlines()
        # a legend, a "------" rule, then one entry per line: " .S xfade  VV->V  ...", " V....D libx264  ..."
        rule = next((i for i, line in enumerate(lines) if line.strip().startswith('---')), -1)
        return {line.split()[1] for line in lines[rule + 1:] if len(line.split()) >= 2}
    return names('-filters'), names('-encoders')


def check_ffmpeg(config: settings.Settings, run: Runner = subprocess.run) -> list[Check]:
    checks = []
    for tool in (config.ffmpeg, config.ffprobe):
        try:
            run([tool, '-version'], capture_output=True, text=True, check=True, timeout=30)
            checks.append(Check(Path(tool).name, 'ok', tool))
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            checks.append(Check(Path(tool).name, 'fail', f'{tool} cannot run ({type(exc).__name__}); install '
                                'Homebrew ffmpeg-full or set GILDED_ECHO_FFMPEG_DIR'))
    if any(c.status == 'fail' for c in checks):
        return checks
    filters, encoders = ffmpeg_capabilities(config.ffmpeg, run)
    missing = [f for f in FILTERS if f not in filters] + [e for e in ENCODERS if e not in encoders]
    if missing:
        hint = ' (subtitles needs a build with libass: brew install ffmpeg-full)' if 'subtitles' in missing else ''
        checks.append(Check('ffmpeg features', 'fail', f'missing: {", ".join(missing)}{hint}'))
    else:
        checks.append(Check('ffmpeg features', 'ok', f'{len(FILTERS)} filters and {len(ENCODERS)} encoders present'))
    return checks


@functools.lru_cache(maxsize=None)
def _ffmpeg_ok(ffmpeg: str, ffprobe: str) -> str:
    config = settings.get()
    problems = [c.detail for c in check_ffmpeg(config) if c.status == 'fail']
    return '; '.join(problems)


def require_ffmpeg() -> None:
    """Raise before a render or Shorts step starts if ffmpeg cannot do everything that step needs."""
    config = settings.get()
    problem = _ffmpeg_ok(config.ffmpeg, config.ffprobe)
    if problem:
        raise ProductionError(f'ffmpeg is not ready: {problem}. Run `python doctor.py` for details.')


def check_fonts(config: settings.Settings) -> Check:
    missing = []
    for name in settings.FONTS:
        path, _ = settings.font_file(name, config)
        if not Path(path).is_file():
            missing.append(f'{name} ({path})')
    if missing:
        return Check('fonts', 'fail', 'missing: ' + ', '.join(missing) +
                     '; on a non-Mac worker set GILDED_ECHO_FONT_DIR to openly licensed replacements')
    source = f'replacements from {config.font_dir} where present' if config.font_dir else 'macOS system fonts'
    return Check('fonts', 'ok', f'{len(settings.FONTS)} fonts ({source})')


def check_voice(config: settings.Settings, find_spec=importlib.util.find_spec) -> Check:
    if find_spec('kokoro') is None:
        return Check('voice (Kokoro)', 'fail', 'the kokoro package is not installed in this Python')
    device = config.tts_device if config.tts_device != 'auto' else 'auto (resolved when the model loads)'
    return Check('voice (Kokoro)', 'ok', f'installed; device {device}')


def check_pixabay(environ=None, env_file=None) -> Check:
    if settings.secret('PIXABAY_API_KEY', environ, env_file):
        return Check('Pixabay key', 'ok', 'configured (value not shown)')
    return Check('Pixabay key', 'warn', 'not configured: scripts using "pixabay" visuals will leave shots unresolved')


def check_disk(folder: Path, needed_gb: float = DISK_NEEDED_GB, usage=shutil.disk_usage) -> Check:
    probe = folder
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = usage(probe).free / 1e9
    status = 'ok' if free >= needed_gb else 'warn'
    return Check('disk space', status, f'{free:.0f} GB free at {probe} (a production can need {needed_gb} GB)')


def total_memory_gb() -> float | None:
    return settings.total_memory_gb()


def check_encoding(config: settings.Settings) -> Check:
    """The profile in force and the encoders it resolves to on this machine (test-encoded, not assumed)."""
    import encoding
    resources = settings.resources(config)
    plan = encoding.plan(config, resources)
    detail = (f'profile {resources.profile}: {resources.render_jobs} render job(s), {resources.frame_threads} drawing '
              f'threads; {plan.describe()}')
    if config.encoder == 'hardware' and not plan.final.hardware:
        return Check('encoding', 'warn', detail + ' (GILDED_ECHO_ENCODER=hardware, but no hardware encoder passed '
                     'a test encode here: falling back to libx264)')
    return Check('encoding', 'ok', detail)


def check_memory(total_gb: float | None = None) -> Check:
    total_gb = total_memory_gb() if total_gb is None else total_gb
    if total_gb is None:
        return Check('memory', 'warn', 'could not read total memory')
    status = 'ok' if total_gb >= MEMORY_WARN_GB else 'warn'
    return Check('memory', status, f'{total_gb:.0f} GB; {os.cpu_count()} CPU cores')


def check_output(folder: Path) -> Check:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / '.doctor_write_test'
        probe.write_text('ok')
        probe.unlink()
        return Check('output folder', 'ok', str(folder))
    except OSError as exc:
        return Check('output folder', 'fail', f'{folder} is not writable ({type(exc).__name__})')


def check_ollama(timeout: float = 1.5) -> Check:
    """Only the automatic search fallback uses the local vision model; curated scripts don't need it."""
    import requests
    try:
        requests.get(settings.get().ollama_host.rstrip('/') + '/api/tags', timeout=timeout).raise_for_status()
        return Check('Ollama (optional)', 'ok', 'running locally')
    except requests.RequestException:
        return Check('Ollama (optional)', 'warn', 'not running: search fallback cannot score images; '
                     'curated visuals still work')


def run_checks(config: settings.Settings | None = None) -> list[Check]:
    config = config or settings.get()
    python_ok = sys.version_info >= (3, 10)
    checks = [Check('python', 'ok' if python_ok else 'fail', sys.version.split()[0])]
    ffmpeg_checks = check_ffmpeg(config)
    checks += ffmpeg_checks
    if all(c.status != 'fail' for c in ffmpeg_checks):
        checks.append(check_encoding(config))
    checks += [check_fonts(config), check_voice(config), check_pixabay(), check_disk(config.output_root),
               check_memory(), check_output(config.output_root), check_ollama()]
    return checks


def main() -> int:
    try:
        config = settings.get()
    except settings.ConfigError as exc:
        print(f'FAIL  configuration: {exc}')
        return 1
    checks = run_checks(config)
    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f'{c.status.upper():5} {c.name:<{width}}  {c.detail}')
    failed = [c for c in checks if c.status == 'fail']
    print(f'\n{"NOT READY" if failed else "READY"}: {len(failed)} failed, '
          f'{sum(c.status == "warn" for c in checks)} warnings')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

"""Video encoder selection: which encoder each stage uses, with what quality settings and how many threads.

Stages:
  intermediate  shot clips and the clean (subtitle-free) chapters. They are decoded again later, so they need
                high quality but no compatibility; the hardware encoder makes them almost free of CPU.
  final         the subtitled chapters that become the deliverable by stream copy, and the Shorts.

Hardware encoders are used only when the profile allows it (settings.resources) and a real test encode with the
exact settings succeeds on this machine: being listed by `ffmpeg -encoders` is not enough (an Intel Mac lists
VideoToolbox but rejects constant-quality mode; a cloud VM may list NVENC without a GPU).

Quality targets must be checked on representative production inputs. The reproducible
benchmark writes VMAF, SSIM, PSNR, output size and CPU measurements; a working encoder
probe establishes availability, not a quality or cost advantage. NVENC has no local
hardware measurement in this repository.

Every encode is appended to the file named by GILDED_ECHO_ENCODE_LOG (set by studio.py per production), so a
benchmark or usage report can count encoding passes and encoded seconds per stage.
"""
from __future__ import annotations

import functools
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass

import settings

APPLE_SILICON = sys.platform == 'darwin' and platform.machine() == 'arm64'

# export quality -> encoder family -> rate/quality arguments
FINAL_QUALITY = {
    'professional': {'libx264': ('-preset', 'medium', '-crf', '18'), 'videotoolbox': ('-q:v', '70'),
                     'nvenc': ('-preset', 'p5', '-rc', 'vbr', '-cq', '19', '-b:v', '0')},
    'high': {'libx264': ('-preset', 'slow', '-crf', '16'), 'videotoolbox': ('-q:v', '75'),
             'nvenc': ('-preset', 'p6', '-rc', 'vbr', '-cq', '17', '-b:v', '0')},
    'draft': {'libx264': ('-preset', 'veryfast', '-crf', '23'), 'videotoolbox': ('-q:v', '50'),
              'nvenc': ('-preset', 'p3', '-rc', 'vbr', '-cq', '26', '-b:v', '0')},
}
INTERMEDIATE = {'libx264': ('-preset', 'medium', '-crf', '17'),          # exactly the pre-optimization setting
                'videotoolbox': ('-q:v', '70'),
                'nvenc': ('-preset', 'p5', '-rc', 'vbr', '-cq', '17', '-b:v', '0')}
LOSSLESS = ('-preset', 'ultrafast', '-qp', '0')                         # libx264, reference renders only
HARDWARE = {'videotoolbox': {'h264': 'h264_videotoolbox', 'hevc': 'hevc_videotoolbox'},
            'nvenc': {'h264': 'h264_nvenc', 'hevc': 'hevc_nvenc'}}


@dataclass(frozen=True)
class Encoder:
    name: str                       # ffmpeg encoder
    quality: tuple[str, ...]
    threads: int = 0                # software encoders only; 0 lets the encoder decide

    @property
    def hardware(self) -> bool:
        return self.name != 'libx264'

    @property
    def codec(self) -> str:
        return 'hevc' if 'hevc' in self.name else 'h264'

    def args(self) -> list[str]:
        out = ['-c:v', self.name, *self.quality]
        if self.threads and not self.hardware:
            out += ['-threads', str(self.threads)]
        if self.codec == 'hevc':
            out += ['-tag:v', 'hvc1']               # plays in QuickTime and Apple devices; YouTube accepts it
        return out + ['-pix_fmt', 'yuv420p']

    def signature(self) -> str:
        """What determines the encoded picture (threads don't): part of cache keys."""
        return f"{self.name}:{' '.join(self.quality)}"


@dataclass(frozen=True)
class EncodePlan:
    intermediate: Encoder
    final: Encoder
    filter_threads: int             # 0 lets ffmpeg decide
    hardware_decode: bool           # decode H.264/HEVC inputs with VideoToolbox (frame-identical, less CPU)
    final_pass: str                 # 'chapters': subtitles burned per chapter, final by stream copy
                                    # 'full': one full-length re-encode with subtitles (the pre-optimization path)

    def filter_args(self, complex_graph: bool = True) -> list[str]:
        if not self.filter_threads:
            return []
        return ['-filter_complex_threads' if complex_graph else '-filter_threads', str(self.filter_threads)]

    def decode_args(self) -> list[str]:
        return ['-hwaccel', 'videotoolbox'] if self.hardware_decode else []

    def describe(self) -> str:
        return (f'intermediate {self.intermediate.signature()}, final {self.final.signature()}, '
                f'{"hardware" if self.hardware_decode else "software"} decode, final pass by {self.final_pass}')


LEGACY_INTERMEDIATE = Encoder('libx264', INTERMEDIATE['libx264'])


@functools.lru_cache(maxsize=None)
def listed_encoders(ffmpeg: str) -> frozenset[str]:
    import doctor
    try:
        return frozenset(doctor.ffmpeg_capabilities(ffmpeg)[1])
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return frozenset()


@functools.lru_cache(maxsize=None)
def works(ffmpeg: str, name: str, quality: tuple[str, ...]) -> bool:
    """A 3-frame test encode with these exact settings succeeds on this machine."""
    if name not in listed_encoders(ffmpeg):
        return False
    try:
        subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=30', '-frames:v', '3',
                        *Encoder(name, quality).args(), '-f', 'null', '-'], check=True, capture_output=True,
                       timeout=30)
        return True
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False


def hardware_family(ffmpeg: str, quality: str = 'professional', codec: str = 'hevc') -> str | None:
    """'videotoolbox' or 'nvenc' if this machine has a working hardware encoder, else None."""
    for family in ('videotoolbox', 'nvenc'):
        if family == 'videotoolbox' and not APPLE_SILICON:
            continue                                  # q:v constant-quality mode needs Apple Silicon
        if (works(ffmpeg, HARDWARE[family]['hevc'], INTERMEDIATE[family]) and
                works(ffmpeg, HARDWARE[family][codec], FINAL_QUALITY[quality][family])):
            return family
    return None


def plan(config: settings.Settings | None = None, resources: settings.Resources | None = None) -> EncodePlan:
    config = config or settings.get()
    resources = resources or settings.resources(config)
    threads, filters = resources.encoder_threads, resources.filter_threads
    if resources.profile == 'legacy':
        return EncodePlan(LEGACY_INTERMEDIATE, Encoder('libx264', FINAL_QUALITY['professional']['libx264']),
                          0, False, 'full')
    if resources.profile == 'reference':
        lossless = Encoder('libx264', LOSSLESS, threads)
        return EncodePlan(lossless, lossless, filters, False, 'chapters')
    wants_hardware = config.encoder == 'hardware' or (config.encoder == 'auto' and resources.hardware)
    family = hardware_family(config.ffmpeg, config.export_quality, config.final_codec) if wants_hardware else None
    if family:
        intermediate = Encoder(HARDWARE[family]['hevc'], INTERMEDIATE[family])
        final = Encoder(HARDWARE[family][config.final_codec], FINAL_QUALITY[config.export_quality][family])
        return EncodePlan(intermediate, final, filters, family == 'videotoolbox', 'chapters')
    return EncodePlan(Encoder('libx264', INTERMEDIATE['libx264'], threads),
                      Encoder('libx264', FINAL_QUALITY[config.export_quality]['libx264'], threads),
                      filters, False, 'chapters')


def log_encode(stage: str, encoder: Encoder | str, seconds: float, started: float, outputs: int = 1) -> None:
    """Append one encode to the production's encode log (no-op when GILDED_ECHO_ENCODE_LOG is unset)."""
    from costs.runtime import record_usage
    record_usage('video_rendering', {'muxed_media_seconds' if encoder=='copy' else 'encoded_media_seconds':seconds},
                 metadata={'encoder':encoder.name if isinstance(encoder,Encoder) else encoder,'encode_stage':stage,'outputs':outputs})
    path = os.environ.get('GILDED_ECHO_ENCODE_LOG')
    if not path:
        return
    name = encoder.name if isinstance(encoder, Encoder) else encoder
    line = json.dumps(dict(stage=stage, encoder=name, seconds=round(seconds, 3), outputs=outputs,
                           wall=round(time.time() - started, 3), pid=os.getpid())) + '\n'
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)   # one short write: safe across processes
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)


def read_encode_log(path) -> list[dict]:
    try:
        return [json.loads(line) for line in open(path) if line.strip()]
    except FileNotFoundError:
        return []


def feed(proc, make_frame, count: int, threads: int = 1) -> None:
    """Write `count` raw frames to an encoder's stdin in order, then close it. With threads > 1 the frames are drawn
    in parallel: Pillow releases the GIL while resampling and drawing (frames came out byte-identical to serial
    drawing in tests), and at most 2 x threads frames are held in memory (about 6 MB each at 1080p)."""
    import lifecycle
    import threading
    expired = threading.Event()

    def timeout_encoder():
        expired.set()
        lifecycle.terminate(proc)

    watchdog = threading.Timer(settings.ffmpeg_timeout(count / 30), timeout_encoder)
    watchdog.daemon = True
    watchdog.start()
    try:
        if threads <= 1:
            for n in range(count):
                proc.stdin.write(make_frame(n))
        else:
            from collections import deque
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(threads) as pool:
                pending = deque()
                for n in range(count):
                    pending.append(pool.submit(make_frame, n))
                    if len(pending) >= 2 * threads:
                        proc.stdin.write(pending.popleft().result())
                while pending:
                    proc.stdin.write(pending.popleft().result())
        proc.stdin.close()
    except BrokenPipeError:
        if expired.is_set():
            from errors import ProductionError
            raise ProductionError('raw-frame encoding timed out and was stopped') from None
        pass                                     # the encoder stopped early; its exit status says why
    except BaseException:
        lifecycle.terminate(proc)
        lifecycle.unregister(proc)
        raise

    finally:
        watchdog.cancel()

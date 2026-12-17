"""Reproducible render benchmark: the same production inputs rendered under each performance profile.

    .venv/bin/python benchmark.py scripts/rise-and-fall-of-nokia.json                 # chapters 1-2, all profiles
    .venv/bin/python benchmark.py scripts/rise-and-fall-of-nokia.json --chapters 0 --configs balanced --ai

What it does
  1. Builds a subset production (the chosen chapters) from an existing production, without changing it: the subset
     reads the original narration, word timings, captions and picked assets, and gets its own script, timeline and
     pre-composed score. Every configuration starts from an empty render cache, so all shot clips, chapters and the
     final video are produced from scratch.
  2. Runs `studio.py <subset> render` once per configuration (a separate process, as in production), sampling the
     process tree: wall time, CPU time (from the kernel's accounting of the finished process tree), peak memory,
     CPU and Metal-GPU utilisation (ioreg; the media engine that runs VideoToolbox is not included in that figure).
  3. Measures each output: size and bitrate, encode passes (from the encode log), a full decode with error count
     and frame count, audio/video stream alignment, burned-in subtitle visibility at caption midpoints and absence
     in caption gaps (the QA check), and VMAF / SSIM / PSNR against the lossless `reference` render.
  4. Optional --ai: vision-check cost cold (empty cache) versus warm (cached), near-duplicate reuse and model
     unloading, on candidate pictures from the production. Needs the local Ollama server.

Writes output/benchmarks/<name>/performance_report.json and performance_report.md. Results are only what was
measured on this machine in this run; nothing is estimated. Runs one configuration at a time with a cool-down in
between, because concurrent renders or a hot machine would distort the comparison.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import platform
import signal
import shutil
import subprocess
import sys
import time
from pathlib import Path

import encoding
import manifests
import monitor
import qa
import settings
import studio

ROOT = Path(__file__).resolve().parent
CONFIGS = ('legacy', 'eco', 'balanced', 'performance', 'balanced-software', 'balanced-h264')
CAPTION_INK = 0.004            # the QA threshold for burned-in text in the caption band


def digest_file(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            sha.update(block)
    return sha.hexdigest()[:16]


def machine() -> dict:
    def sysctl(name):
        try:
            return subprocess.run(['sysctl', '-n', name], capture_output=True, text=True, timeout=5).stdout.strip()
        except OSError:
            return ''
    ffmpeg = subprocess.run([settings.get().ffmpeg, '-version'], capture_output=True, text=True, timeout=30).stdout.splitlines()
    return dict(platform=platform.platform(), cpu=sysctl('machdep.cpu.brand_string') or platform.processor(),
                cores=os.cpu_count(), performance_cores=sysctl('hw.perflevel0.physicalcpu') or None,
                efficiency_cores=sysctl('hw.perflevel1.physicalcpu') or None,
                memory_gb=round(settings.total_memory_gb() or 0, 1), python=platform.python_version(),
                ffmpeg=ffmpeg[0] if ffmpeg else '')


# ---- the subset production ----------------------------------------------------------------------------------------

def subset(script_path: Path, chapters: list[int]) -> tuple[dict, dict, Path]:
    """(subset script, subset timeline, source production folder) for consecutive chapters starting at 0."""
    script = json.loads(script_path.read_text())
    if chapters != list(range(len(chapters))):
        raise SystemExit('--chapters must be consecutive and start at 0 (e.g. 0 or 0-1), so timings stay identical')
    source = settings.get().output_root / script['slug']
    timeline = json.loads((source / 'timeline.json').read_text())
    sub = copy.deepcopy(script)
    sub['chapters'] = script['chapters'][:len(chapters)]
    if sub.get('score'):
        sub['score']['moods'] = script['score']['moods'][:len(chapters)]
    sub.pop('shorts', None)
    beats = [b for b in timeline['beats'] if b['chapter'] < len(chapters)]
    return sub, dict(total=beats[-1]['end'], beats=beats), source


def prepare(folder: Path, sub: dict, timeline: dict, source: Path, score_dir: Path) -> Path:
    """A production folder for one configuration: links to the source's read-only inputs, an empty render cache."""
    root = folder / sub['slug']
    (root / 'visuals').mkdir(parents=True)
    (folder / 'script.json').write_text(json.dumps(sub, indent=1))
    (root / 'timeline.json').write_text(json.dumps(timeline, indent=1))
    shutil.copyfile(source / 'visuals' / 'picks.json', root / 'visuals' / 'picks.json')
    for name in ('beats', 'narration.wav', 'captions.srt'):
        (root / name).symlink_to(source / name)
    for name in ('score.wav', 'score.json'):
        if (score_dir / name).exists():
            shutil.copyfile(score_dir / name, root / name)
    return root


# ---- one run --------------------------------------------------------------------------------------------------------

def render(config: str, folder: Path, root: Path, slug: str, timeout: float, log_name: str = 'render.log') -> dict:
    profile, _, variant = config.partition('-')
    env = dict(os.environ, GILDED_ECHO_PROFILE=profile, GILDED_ECHO_OUTPUT_ROOT=str(folder),
               GILDED_ECHO_ENCODER='software' if variant == 'software' else 'auto',
               GILDED_ECHO_EXPORT_QUALITY='professional',
               GILDED_ECHO_FINAL_CODEC='h264' if variant == 'h264' else 'hevc')
    for name in ('GILDED_ECHO_WORKERS', 'GILDED_ECHO_THREADS', 'GILDED_ECHO_ENCODER_THREADS', 'GILDED_ECHO_FILTER_THREADS'):
        env.pop(name, None)                                   # the profile alone decides
    load_before = os.getloadavg()
    log = open(folder / log_name, 'w')
    started = time.time()
    timed_out = False
    proc = subprocess.Popen([sys.executable, str(ROOT / 'studio.py'), str(folder / 'script.json'), 'render'],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        with monitor.Monitor(root_pid=proc.pid, interval=1.0) as watch:
            deadline = started + timeout
            while True:
                pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
                if pid:
                    break
                if time.time() > deadline:
                    timed_out = True
                    os.killpg(proc.pid, signal.SIGTERM)
                    grace = time.monotonic() + 15
                    while time.monotonic() < grace:
                        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
                        if pid:
                            break
                        time.sleep(0.2)
                    if not pid:
                        os.killpg(proc.pid, signal.SIGKILL)
                        pid, status, usage = os.wait4(proc.pid, 0)
                    break
                time.sleep(0.2)
    except BaseException:
        # The process group belongs to the child session created above.
        # Cancellation never targets a system-wide executable name.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=15)
        except ProcessLookupError:
            pass
        raise
    finally:
        log.close()
    wall = time.time() - started
    proc.returncode = os.waitstatus_to_exitcode(status)
    cpu = usage.ru_utime + usage.ru_stime                        # the process and every child it waited for
    return dict(config=config, exit_code=124 if timed_out else proc.returncode, timed_out=timed_out,
                wall_seconds=round(wall, 1), cpu_seconds=round(cpu, 1),
                load_average_before=[round(x, 2) for x in load_before], monitor=watch.summary(),
                output=str((root / f'{slug}.mp4').relative_to(folder.parent)))


# ---- measurements ---------------------------------------------------------------------------------------------------

def ffprobe_json(path: Path, *args) -> dict:
    out = subprocess.run([settings.get().ffprobe, '-v', 'error', '-print_format', 'json', *args, str(path)],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    return json.loads(out)


def streams(path: Path) -> dict:
    data = ffprobe_json(path, '-show_streams', '-show_format')
    video = next(s for s in data['streams'] if s['codec_type'] == 'video')
    audio = next((s for s in data['streams'] if s['codec_type'] == 'audio'), {})
    v_start, a_start = float(video.get('start_time', 0)), float(audio.get('start_time', 0) or 0)
    v_dur, a_dur = float(video.get('duration', 0)), float(audio.get('duration', 0) or 0)
    return dict(size_bytes=int(data['format']['size']), format_duration=float(data['format']['duration']),
                bitrate_mbps=round(int(data['format']['bit_rate']) / 1e6, 2), video_codec=video['codec_name'],
                profile=video.get('profile'), tag=video.get('codec_tag_string'), pix_fmt=video.get('pix_fmt'),
                width=video['width'], height=video['height'], frame_rate=video['r_frame_rate'],
                video_bitrate_mbps=round(int(video.get('bit_rate', 0)) / 1e6, 2),
                audio_codec=audio.get('codec_name'), video_start=v_start, audio_start=a_start,
                video_duration=v_dur, audio_duration=a_dur,
                start_offset_ms=round((a_start - v_start) * 1000, 1),
                end_offset_ms=round(((a_start + a_dur) - (v_start + v_dur)) * 1000, 1))


def decode_check(path: Path) -> dict:
    """Decode every video frame: errors and the frame count prove the stream (including joins) plays cleanly."""
    started = time.time()
    # one multi-threaded decode reports both the errors and the decoded frame count (ffprobe -count_frames decodes
    # on a single thread: 32 minutes for a 6 GB lossless file)
    threads = str(max(1, settings.resources().encoder_threads))
    out = subprocess.run([settings.get().ffmpeg, '-v', 'error', '-threads', threads,
                          '-nostats', '-progress', 'pipe:1', '-i', str(path),
                          '-map', '0:v', '-f', 'null', '-'], capture_output=True, text=True, timeout=7200)
    errors = [line for line in out.stderr.splitlines() if line.strip()]
    counts = [line.split('=', 1)[1] for line in out.stdout.splitlines() if line.startswith('frame=')]
    return dict(exit_code=out.returncode, errors=len(errors), first_errors=errors[:5],
                frames=int(counts[-1]) if counts else 0, seconds=round(time.time() - started, 1))


def subtitle_check(final: Path, clean: Path, cues: list, total: float, samples: int = 24) -> dict:
    inside = [c for c in cues if c[1] <= total]
    step = max(1, len(inside) // samples)
    chosen = inside[::step][:samples]
    gaps = [(a[1] + b[0]) / 2 for a, b in zip(inside, inside[1:]) if b[0] - a[1] >= 0.4][:8]
    shown = [qa.caption_ink(qa.grab(final, (a + b) / 2), qa.grab(clean, (a + b) / 2)) for a, b, _ in chosen]
    stray = [qa.caption_ink(qa.grab(final, t), qa.grab(clean, t)) for t in gaps]
    return dict(cues_sampled=len(chosen), cues_visible=sum(ink > CAPTION_INK for ink in shown),
                gaps_sampled=len(gaps), gaps_with_text=sum(ink > CAPTION_INK for ink in stray),
                min_cue_ink=round(min(shown), 4) if shown else None)


def quality(distorted: Path, reference: Path, folder: Path, chapter_frames: list[int]) -> dict:
    """VMAF (with SSIM and PSNR features) of a render against the lossless reference render of the same inputs."""
    log = folder / 'vmaf.json'
    threads = max(1, settings.resources().filter_threads)
    graph = ('[0:v]setpts=PTS-STARTPTS[d];[1:v]setpts=PTS-STARTPTS[r];'
             f"[d][r]libvmaf=log_fmt=json:log_path={log.name}:n_threads={threads}:"
             "feature=name=float_ssim|name=psnr")
    started = time.time()
    subprocess.run([settings.get().ffmpeg, '-v', 'error', '-threads', str(threads), '-i', str(distorted),
                    '-threads', str(threads), '-i', str(reference), '-filter_complex_threads', str(threads),
                    '-lavfi', graph, '-f', 'null', '-'], check=True, cwd=folder, capture_output=True, timeout=7200)
    data = json.loads(log.read_text())
    frames = [f['metrics'] for f in data['frames']]
    vmaf = sorted(f['vmaf'] for f in frames)
    pooled = data.get('pooled_metrics', {})

    def mean(key, rows):
        return round(sum(r[key] for r in rows) / len(rows), 3) if rows else None

    per_chapter, at = [], 0
    for count in chapter_frames:
        rows = frames[at:at + count]
        per_chapter.append(dict(frames=len(rows), vmaf_mean=mean('vmaf', rows), vmaf_min=round(min(
            (r['vmaf'] for r in rows), default=0), 2)))
        at += count
    return dict(frames=len(frames), vmaf_mean=round(pooled.get('vmaf', {}).get('mean', mean('vmaf', frames)), 3),
                vmaf_min=round(vmaf[0], 2), vmaf_p1=round(vmaf[len(vmaf) // 100], 2),
                ssim_mean=mean('float_ssim', frames), psnr_y_mean=mean('psnr_y', frames),
                per_chapter=per_chapter, seconds=round(time.time() - started, 1))


def encode_summary(root: Path, output_seconds: float) -> dict:
    rows = encoding.read_encode_log(root / 'encodes.jsonl')
    stages: dict[str, dict] = {}
    for row in rows:
        stage = stages.setdefault(row['stage'], dict(encodes=0, media_seconds=0.0, encoders=set()))
        stage['encodes'] += 1
        stage['media_seconds'] = round(stage['media_seconds'] + row['seconds'], 1)
        stage['encoders'].add(row['encoder'])
    for stage in stages.values():
        stage['encoders'] = sorted(stage['encoders'])
    encoded = sum(s['media_seconds'] for name, s in stages.items() if name != 'mux')
    joined_by_copy = 'mux' in stages
    return dict(stages=stages, encoded_media_seconds=round(encoded, 1),
                encoded_per_output_second=round(encoded / output_seconds, 2) if output_seconds else None,
                lossy_generations_in_deliverable=2 if joined_by_copy else 3)


def render_cache_bytes(root: Path) -> int:
    return sum(p.stat().st_size for p in (root / 'render').glob('*') if p.is_file())


# ---- vision checks --------------------------------------------------------------------------------------------------

def ollama_rss_mb() -> float:
    out = subprocess.run(['ps', '-A', '-o', 'rss=,command='], capture_output=True, text=True, timeout=10).stdout
    return round(sum(int(line.split(None, 1)[0]) for line in out.splitlines()
                     if 'ollama' in line.split(None, 1)[-1].lower()) / 1024, 1)


def ai_benchmark(sub: dict, timeline: dict, source: Path, folder: Path, count: int = 8) -> dict:
    from PIL import Image

    from src.visual_quality import VisualQualityEvaluator
    picks = json.loads((source / 'visuals' / 'picks.json').read_text())
    shots = studio.shots_of(sub, timeline, source)
    cases = []
    for shot in shots:
        pick = picks.get(str(shot['index'])) or {}
        path = Path(pick.get('local_path', ''))
        poster = path.with_suffix('.jpg') if path.suffix == '.mp4' else path
        if poster.suffix.lower() in ('.jpg', '.jpeg', '.png') and poster.exists() and not pick.get('graphic'):
            cases.append((poster, shot['text'], shot['visual'].get('query') or shot['text']))
        if len(cases) == count:
            break
    cache = folder / 'vision_cache'

    def run(evaluator):
        started = time.time()
        for image, narration, query in cases:
            evaluator.evaluate(image, narration, query)
        return round(time.time() - started, 1)

    resident_before = ollama_rss_mb()
    cold = VisualQualityEvaluator(cache_dir=cache)
    try:
        cold_seconds = run(cold)
        if not cases:
            return dict(skipped='no eligible photographic candidates')
        duplicate = folder / 'resized_copy.jpg'
        with Image.open(cases[0][0]) as im:
            im.convert('RGB').resize((im.width * 3 // 4, im.height * 3 // 4)).save(duplicate, quality=88)
        calls = cold.stats['model_calls']
        cold.evaluate(duplicate, cases[0][1], cases[0][2])
        duplicate_reused = cold.stats['model_calls'] == calls
        resident_loaded = ollama_rss_mb()
        warm = VisualQualityEvaluator(cache_dir=cache)
        warm_seconds = run(warm)
        for evaluator in (cold, warm):
            requests = sum(evaluator.stats[k] for k in ('model_calls', 'cache_hits', 'duplicate_hits', 'basic_rejections'))
            evaluator.stats['cache_hit_rate'] = round(evaluator.stats['cache_hits'] / requests, 4) if requests else None
        released = cold.release()
        time.sleep(3)
        return dict(model=cold.model, pictures=len(cases), cold=dict(seconds=cold_seconds, **cold.stats),
                    warm=dict(seconds=warm_seconds, **warm.stats), resized_copy_reused=duplicate_reused,
                    ollama_rss_mb=dict(before=resident_before, loaded=resident_loaded, after_release=ollama_rss_mb()),
                    unload_requested=released)
    finally:
        cold.release()


# ---- report ---------------------------------------------------------------------------------------------------------

def ratio(a, b):
    return round(a / b, 3) if a is not None and b else None


def markdown(report: dict) -> str:
    inputs, rows = report['inputs'], report['runs']
    lines = [f"# Render benchmark: {report['name']}", '',
             f"Measured {report['date']} on {report['machine']['cpu']} ({report['machine']['cores']} cores, "
             f"{report['machine']['memory_gb']} GB), {report['machine']['ffmpeg']}.", '',
             f"Inputs: `{inputs['script']}` chapters {inputs['chapters']}, {inputs['output_seconds']:.1f} s of "
             f"documentary, {inputs['shots']} shot clips; identical for every configuration (input digests in the "
             'JSON). Every configuration started from an empty render cache. One run each, in the order listed, '
             f"with a {report['cooldown_seconds']} s pause between runs.", '',
             '## Time, CPU and memory', '',
             '| Config | Wall | CPU time | CPU s per output s | Mean CPU (cores) | Peak CPU (cores) | Peak memory '
             '| Mean GPU % (system) | vs legacy wall | vs legacy CPU |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    legacy = next((r for r in rows if r['config'] == 'legacy'), None)
    for r in rows:
        m = r['monitor']
        lines.append(
            f"| {r['config']} | {r['wall_seconds']:.0f} s | {r['cpu_seconds']:.0f} s | "
            f"{r['cpu_seconds'] / inputs['output_seconds']:.2f} | "
            f"{r['cpu_seconds'] / r['wall_seconds']:.1f} | {m['peak_cpu_percent'] / 100:.1f} | "
            f"{m['peak_rss_mb'] / 1024:.2f} GB | {m.get('mean_gpu_percent') if m.get('mean_gpu_percent') is not None else 'n/a'} | "
            f"{ratio(r['wall_seconds'], legacy['wall_seconds']) if legacy else 'n/a'} | "
            f"{ratio(r['cpu_seconds'], legacy['cpu_seconds']) if legacy else 'n/a'} |")
    lines += ['', 'Mean CPU (cores) is CPU time divided by wall time: how many cores were busy on average. '
              'GPU % is the whole machine\'s Metal GPU utilisation from ioreg (the display and other apps count too), '
              'so it is context, not a cost of the render; VideoToolbox encoding runs on the separate media engine '
              'and does not appear in it. Peak memory is the render\'s whole process tree.', '',
              '## Output', '',
              '| Config | Codec | Size | Bitrate | Encoded s per output s | Lossy generations | Decode errors | '
              'Frames | A/V start / end offset | Subtitles visible | Text in gaps |',
              '|---|---|---:|---:|---:|---:|---:|---:|---|---|---|']
    for r in rows:
        if 'streams' not in r:                       # the render failed: nothing to measure
            continue
        s, d, e, sub = r['streams'], r['decode'], r['encodes'], r['subtitles']
        lines.append(
            f"| {r['config']} | {s['video_codec']} {s['tag']} | {s['size_bytes'] / 1e6:.0f} MB | "
            f"{s['video_bitrate_mbps']} Mbps | {e['encoded_per_output_second']} | "
            f"{e['lossy_generations_in_deliverable'] if r['config'] != 'reference' else '0 (lossless)'} | "
            f"{d['errors']} | {d['frames']} | {s['start_offset_ms']} / {s['end_offset_ms']} ms | "
            f"{sub['cues_visible']}/{sub['cues_sampled']} | {sub['gaps_with_text']}/{sub['gaps_sampled']} |")
    lines += ['', '## Picture quality against the lossless reference', '',
              '| Config | VMAF mean | VMAF 1st percentile | VMAF min | SSIM | PSNR-Y | Per chapter (mean / min) |',
              '|---|---:|---:|---:|---:|---:|---|']
    for r in rows:
        q = r.get('quality')
        if not q:
            continue
        chapters = '; '.join(f"{c['vmaf_mean']:.2f} / {c['vmaf_min']:.1f}" for c in q['per_chapter'])
        lines.append(f"| {r['config']} | {q['vmaf_mean']:.2f} | {q['vmaf_p1']:.2f} | {q['vmaf_min']:.2f} | "
                     f"{q['ssim_mean']} | {q['psnr_y_mean']} | {chapters} |")
    if report.get('ai') and not report['ai'].get('skipped'):
        ai = report['ai']
        lines += ['', '## Vision checks', '',
                  f"{ai['pictures']} candidate pictures with {ai['model']}:", '',
                  f"- Cold cache: {ai['cold']['model_calls']} model calls, {ai['cold']['seconds']} s "
                  f"({ai['cold']['basic_rejections']} rejected without the model).",
                  f"- Warm cache (the same pictures again, as when visuals are re-run): "
                  f"{ai['warm']['model_calls']} model calls, {ai['warm']['cache_hits']} cache hits, "
                  f"{ai['warm']['seconds']} s.",
                  f"- A resized copy of a judged picture reused its verdict: {ai['resized_copy_reused']}.",
                  f"- Ollama resident memory: {ai['ollama_rss_mb']['before']} MB before, "
                  f"{ai['ollama_rss_mb']['loaded']} MB with the model loaded, "
                  f"{ai['ollama_rss_mb']['after_release']} MB 3 s after release().", '']
    failed = [r['config'] for r in rows if r['exit_code'] or r.get('quality_error')]
    if failed:
        lines += ['', f"**Failed runs:** {', '.join(failed)} (see render.log in their folders)."]
    if report.get('resume_validation'):
        resume = report['resume_validation']
        lines += ['', '## Resume validation', '',
                  f"Output bytes unchanged: {resume['unchanged_output']}.", '']
        for index, check in enumerate(resume['runs'], 1):
            lines.append(f"- Resume {index}: {check['wall_seconds']} s wall, {check['cpu_seconds']} s CPU, "
                         f"{check['new_encode_log_entries']} new encode-log entries.")
    if report.get('validation_notes'):
        lines += ['', '## Measurement limits', ''] + ['- ' + note for note in report['validation_notes']]
    return '\n'.join(lines) + '\n' 


def write_report(folder, report):
    from inference import atomic_json
    atomic_json(folder / 'performance_report.json', report)
    part = folder / 'performance_report.md.part'
    part.write_text(markdown(report))
    part.replace(folder / 'performance_report.md')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('script', type=Path)
    parser.add_argument('--beats', type=int, help='limit to the first N narration beats in chapter 0 for a smoke benchmark')
    parser.add_argument('--chapters', default='0-1', help='consecutive chapters from 0, e.g. 0 or 0-1 (default 0-1)')
    parser.add_argument('--configs', default=','.join(CONFIGS), help=f"comma-separated, from {', '.join(CONFIGS)}")
    parser.add_argument('--no-reference', action='store_true', help='skip the lossless reference and VMAF')
    parser.add_argument('--ai', action='store_true', help='also benchmark the vision-check cache (needs Ollama)')
    parser.add_argument('--cooldown', type=float, default=90, help='seconds to rest between runs (default 90)')
    parser.add_argument('--timeout', type=float, default=7200, help='seconds allowed per render (default 7200)')
    parser.add_argument('--name', default='')
    parser.add_argument('--keep-reference-cache', action='store_true',
                        help='keep the lossless reference clips (tens of GB); by default only its final video is kept')
    args = parser.parse_args()
    first, _, last = args.chapters.partition('-')
    chapters = list(range(int(first), int(last or first) + 1))
    configs = [c.strip() for c in args.configs.split(',') if c.strip()]
    unknown = [c for c in configs if c not in CONFIGS]
    if unknown:
        parser.error(f'unknown configs {unknown}')
    import doctor
    doctor.require_ffmpeg()
    sub, timeline, source = subset(args.script, chapters)
    if args.beats is not None:
        if args.beats < 1 or chapters != [0]:
            parser.error('--beats requires --chapters 0 and a positive count')
        sub['chapters'] = sub['chapters'][:1]
        sub['chapters'][0]['beats'] = sub['chapters'][0]['beats'][:args.beats]
        timeline['beats'] = timeline['beats'][:args.beats]
        timeline['total'] = timeline['beats'][-1]['end']
    name = args.name or f"{sub['slug']}-ch{args.chapters}-{dt.datetime.now():%Y%m%d-%H%M%S}"
    bench = settings.get().output_root.parent / 'benchmarks' / name
    bench.mkdir(parents=True)
    score_dir = bench / 'shared'
    score_dir.mkdir()
    shots = studio.shots_of(sub, timeline, source)
    if sub.get('score'):                       # composed once, outside the timed runs: it is not encoding work
        (score_dir / 'timeline.json').write_text(json.dumps(timeline))
        os.symlink(source / 'beats', score_dir / 'beats')
        studio.step_score(sub, score_dir)
    total = timeline['total']
    picks = json.loads((source / 'visuals' / 'picks.json').read_text())
    asset_digests = {}
    for shot in shots:
        asset = picks.get(str(shot['index']), {})
        for field in ('local_path', 'poster'):
            path = Path(asset.get(field, ''))
            if path.is_file():
                asset_digests[str(path)] = digest_file(path)
    by_chapter, _ = studio.plan_render(sub, source, timeline, shots, picks)
    chapter_frames = [round((cs[-1]['end'] - cs[0]['start']) * studio.FPS) for cs in by_chapter.values()]
    inputs = dict(beats=args.beats, script=str(args.script), chapters=args.chapters, output_seconds=round(total, 3),
                  shots=sum(len(cs) for cs in by_chapter.values()), chapter_frames=chapter_frames,
                  digests=dict(assets=asset_digests, script=hashlib.sha256(json.dumps(sub, sort_keys=True).encode()).hexdigest()[:16],
                               timeline=hashlib.sha256(json.dumps(timeline, sort_keys=True).encode()).hexdigest()[:16],
                               picks=digest_file(source / 'visuals' / 'picks.json'),
                               narration=digest_file(source / 'narration.wav'),
                               captions=digest_file(source / 'captions.srt')))
    report = dict(name=name, date=dt.datetime.now().isoformat(timespec='seconds'), machine=machine(),
                  inputs=inputs, cooldown_seconds=args.cooldown, runs=[], ai=None)
    cues = manifests.parse_srt((source / 'captions.srt').read_text())
    order = ([] if args.no_reference else ['reference']) + configs
    reference_output = None
    for n, config in enumerate(order):
        if n:
            print(f'Cooling down {args.cooldown:.0f} s', flush=True)
            time.sleep(args.cooldown)
        folder = bench / config
        root = prepare(folder, sub, timeline, source, score_dir)
        print(f'[{config}] rendering {total:.1f} s ...', flush=True)
        run = render(config, folder, root, sub['slug'], args.timeout)
        print(f"[{config}] exit {run['exit_code']}, {run['wall_seconds']} s wall, {run['cpu_seconds']} s CPU", flush=True)
        output = root / f"{sub['slug']}.mp4"
        if run['exit_code'] or not output.exists():
            report['runs'].append(run)
            write_report(bench, report)
            continue
        run['streams'] = streams(output)
        run['decode'] = decode_check(output)
        run['subtitles'] = subtitle_check(output, root / 'render' / 'visuals.mp4', cues, total)
        run['encodes'] = encode_summary(root, total)
        if config == 'reference':
            run['encodes']['lossy_generations_in_deliverable'] = 0
        run['render_cache_bytes'] = render_cache_bytes(root)
        if config == 'reference':
            reference_output = output
            if not args.keep_reference_cache:     # lossless scratch clips: only the final video is needed
                removed = render_cache_bytes(root)
                shutil.rmtree(root / 'render')
                run['reference_cache_removed_bytes'] = removed
        elif reference_output:
            print(f'[{config}] measuring VMAF against the reference', flush=True)
            try:
                run['quality'] = quality(output, reference_output, folder, chapter_frames)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                run['quality_error'] = f'{type(exc).__name__}: quality measurement failed; inspect the local FFmpeg build'
        report['runs'].append(run)
        write_report(bench, report)
    if args.ai:
        print('Vision-check benchmark', flush=True)
        (bench / 'ai').mkdir()
        report['ai'] = ai_benchmark(sub, timeline, source, bench / 'ai')
    write_report(bench, report)
    print(f'Report: {bench / "performance_report.md"}', flush=True)
    return 0 if all(not r['exit_code'] and not r.get('quality_error') for r in report['runs']) else 1


if __name__ == '__main__':
    sys.exit(main())

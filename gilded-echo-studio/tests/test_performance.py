"""Performance profiles, encoder selection, process lifecycle and monitoring. Offline and deterministic: hardware
encoder detection is mocked, and the only processes started are short `sleep`/`python` children of this test."""
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import encoding
import lifecycle
import monitor
import settings
import studio
import usage
from errors import ProductionError

M4_PRO = dict(cores=14, memory_gb=24.0)


def profile(name, **env):
    return settings.load({'GILDED_ECHO_PROFILE': name, **env})


# ---- profiles -----------------------------------------------------------------------------------------------------

def test_balanced_is_the_default_and_draws_on_four_threads():
    res = settings.resources(settings.load({}), **M4_PRO)
    assert (res.profile, res.render_jobs, res.frame_threads, res.encoder_threads, res.hardware) == \
        ('balanced', 1, 4, 4, True)


def test_eco_is_one_job_two_threads_at_lower_priority():
    res = settings.resources(profile('eco'), **M4_PRO)
    assert (res.render_jobs, res.frame_threads, res.filter_threads, res.nice, res.vision_keep_alive) == \
        (1, 2, 2, 10, '1m')


@pytest.mark.parametrize('cores, memory, jobs, threads', [(14, 24.0, 3, 3), (8, 16.0, 2, 3), (4, 8.0, 1, 3),
                                                          (32, 64.0, 4, 7)])
def test_performance_sizes_jobs_to_cores_and_memory(cores, memory, jobs, threads):
    res = settings.resources(profile('performance'), cores=cores, memory_gb=memory)
    assert (res.render_jobs, res.frame_threads) == (jobs, threads)
    assert res.render_jobs * 6 <= max(memory, 6)                     # about 6 GB per concurrent render job


def test_legacy_reproduces_the_old_renderer():
    res = settings.resources(profile('legacy'), **M4_PRO)
    assert (res.render_jobs, res.frame_threads, res.hardware) == (5, 1, False)


def test_worker_and_thread_overrides():
    res = settings.resources(profile('eco', GILDED_ECHO_WORKERS='2', GILDED_ECHO_THREADS='6'), **M4_PRO)
    assert (res.render_jobs, res.frame_threads, res.encoder_threads, res.filter_threads) == (2, 6, 6, 6)


@pytest.mark.parametrize('env', [{'GILDED_ECHO_PROFILE': 'turbo'}, {'GILDED_ECHO_ENCODER': 'gpu'},
                                 {'GILDED_ECHO_EXPORT_QUALITY': 'ultra'}, {'GILDED_ECHO_FINAL_CODEC': 'av1'},
                                 {'GILDED_ECHO_THREADS': '0'}])
def test_bad_performance_settings_are_rejected(env):
    with pytest.raises(settings.ConfigError):
        settings.load(env)


def test_ffmpeg_timeout_scales_with_media_length():
    config = settings.load({})
    assert settings.ffmpeg_timeout(5, config) == 600                # never less than ten minutes
    assert settings.ffmpeg_timeout(300, config) == 300 * config.ffmpeg_timeout_factor


# ---- encoders -----------------------------------------------------------------------------------------------------

def test_legacy_encoder_arguments_match_the_old_commands():
    assert encoding.LEGACY_INTERMEDIATE.args() == ['-c:v', 'libx264', '-preset', 'medium', '-crf', '17',
                                                   '-pix_fmt', 'yuv420p']


def test_frame_writer_command_is_unchanged_by_default(monkeypatch):
    seen = {}
    monkeypatch.setattr(lifecycle, 'start', lambda cmd, **kw: seen.setdefault('cmd', cmd))
    studio.frame_writer('out.mp4', 2.0)
    old = [settings.get().ffmpeg, '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '1920x1080',
           '-r', '30', '-i', '-', '-frames:v', '60', '-c:v', 'libx264', '-preset', 'medium', '-crf', '17',
           '-pix_fmt', 'yuv420p', 'out.mp4']
    assert seen['cmd'] == old


def test_hevc_is_tagged_and_threads_apply_to_software_only():
    hevc = encoding.Encoder('hevc_videotoolbox', ('-q:v', '70'), threads=4)
    assert hevc.args() == ['-c:v', 'hevc_videotoolbox', '-q:v', '70', '-tag:v', 'hvc1', '-pix_fmt', 'yuv420p']
    x264 = encoding.Encoder('libx264', ('-crf', '18'), threads=4)
    assert x264.args() == ['-c:v', 'libx264', '-crf', '18', '-threads', '4', '-pix_fmt', 'yuv420p']
    assert x264.signature() == encoding.Encoder('libx264', ('-crf', '18'), threads=1).signature()


@pytest.fixture
def hardware(monkeypatch):
    """Pretend to be an Apple Silicon Mac whose VideoToolbox encoders work (or not)."""
    state = {'works': True}
    monkeypatch.setattr(encoding, 'APPLE_SILICON', True)
    monkeypatch.setattr(encoding, 'works', lambda ffmpeg, name, quality: state['works'])
    return state


def test_plan_uses_videotoolbox_hevc_when_it_works(hardware):
    config = settings.load({})
    plan = encoding.plan(config, settings.resources(config, **M4_PRO))
    assert plan.intermediate.name == plan.final.name == 'hevc_videotoolbox'
    assert plan.final.quality == ('-q:v', '70')
    assert plan.hardware_decode and plan.final_pass == 'chapters'
    assert plan.decode_args() == ['-hwaccel', 'videotoolbox']
    assert plan.filter_args() == ['-filter_complex_threads', '4']


def test_plan_can_export_h264(hardware):
    config = settings.load({'GILDED_ECHO_FINAL_CODEC': 'h264'})
    plan = encoding.plan(config, settings.resources(config, **M4_PRO))
    assert plan.final.name == 'h264_videotoolbox' and plan.intermediate.name == 'hevc_videotoolbox'


def test_plan_falls_back_to_threaded_x264_without_hardware(hardware):
    hardware['works'] = False
    config = settings.load({})
    plan = encoding.plan(config, settings.resources(config, **M4_PRO))
    assert plan.final.name == 'libx264' and plan.final.threads == 4 and not plan.hardware_decode
    assert plan.final.quality == ('-preset', 'medium', '-crf', '18')
    assert plan.final_pass == 'chapters'


def test_software_encoder_can_be_forced(hardware):
    config = settings.load({'GILDED_ECHO_ENCODER': 'software'})
    assert encoding.plan(config, settings.resources(config, **M4_PRO)).final.name == 'libx264'


def test_legacy_and_reference_plans(hardware):
    config = profile('legacy')
    legacy = encoding.plan(config, settings.resources(config, **M4_PRO))
    assert legacy.intermediate == encoding.LEGACY_INTERMEDIATE and legacy.final_pass == 'full'
    assert legacy.filter_args() == [] and legacy.decode_args() == []
    config = profile('reference')
    reference = encoding.plan(config, settings.resources(config, **M4_PRO))
    assert reference.final.quality == encoding.LOSSLESS and not reference.hardware_decode


def test_videotoolbox_is_not_tried_off_apple_silicon(monkeypatch):
    tried = []
    monkeypatch.setattr(encoding, 'APPLE_SILICON', False)
    monkeypatch.setattr(encoding, 'works', lambda ffmpeg, name, quality: tried.append(name) or False)
    assert encoding.hardware_family('ffmpeg') is None
    assert tried == ['hevc_nvenc']


# ---- chapters -------------------------------------------------------------------------------------------------------

def test_chapter_subtitles_clip_and_shift_to_the_chapter_clock():
    cues = [(1.0, 3.0, 'before'), (9.0, 11.0, 'across'), (12.0, 14.0, 'inside'), (25.0, 26.0, 'after')]
    srt = studio.chapter_subtitles(cues, 10.0, 20.0)
    assert srt == ('1\n00:00:00,000 --> 00:00:01,000\nacross\n\n'
                   '2\n00:00:02,000 --> 00:00:04,000\ninside\n\n')


def test_chapter_keys_keep_old_chapters_for_the_legacy_encoder(hardware):
    shots = [dict(clip=Path('shot_001_abc.mp4'), start=0.0, end=4.0), dict(clip=Path('shot_002_def.mp4'), start=4.0,
                                                                          end=9.5)]
    old_key = studio.digest([['shot_001_abc.mp4', 0.0, 4.0], ['shot_002_def.mp4', 4.0, 9.5], 9.5, 1.0, 1.0, studio.XF])
    legacy = encoding.plan(profile('legacy'), settings.resources(profile('legacy'), **M4_PRO))
    clean, subtitled = studio.chapter_keys(shots, 9.5, 1.0, 1.0, legacy, 'srt')
    assert clean == old_key                                          # assembled chapters stay valid
    config = settings.load({})
    hevc = encoding.plan(config, settings.resources(config, **M4_PRO))
    new_clean, new_sub = studio.chapter_keys(shots, 9.5, 1.0, 1.0, hevc, 'srt')
    assert new_clean != old_key and new_sub != subtitled
    assert studio.chapter_keys(shots, 9.5, 1.0, 1.0, hevc, 'other captions')[1] != new_sub
    assert studio.chapter_keys(shots, 9.5, 1.0, 1.0, hevc, 'other captions')[0] == new_clean


# ---- frame drawing --------------------------------------------------------------------------------------------------

class FakeEncoder:
    def __init__(self, fail_after=None):
        self.frames, self.closed, self.fail_after = [], False, fail_after
        self.stdin = self
        self.pid = 999_999_999

    def write(self, data):
        if self.fail_after is not None and len(self.frames) >= self.fail_after:
            raise BrokenPipeError
        self.frames.append(data)

    def close(self):
        self.closed = True

    def poll(self):
        return 0


def test_threaded_drawing_keeps_frame_order():
    def draw(n):
        time.sleep(random.random() / 500)
        return n.to_bytes(2, 'big')
    proc = FakeEncoder()
    encoding.feed(proc, draw, 200, threads=6)
    assert [int.from_bytes(f, 'big') for f in proc.frames] == list(range(200)) and proc.closed


def test_drawing_stops_quietly_when_the_encoder_exits():
    proc = FakeEncoder(fail_after=5)
    encoding.feed(proc, lambda n: b'x', 50, threads=3)
    assert len(proc.frames) == 5


def test_drawing_errors_propagate():
    def draw(n):
        if n == 7:
            raise ValueError('bad frame')
        return b'x'
    with pytest.raises(ValueError, match='bad frame'):
        encoding.feed(FakeEncoder(), draw, 20, threads=4)


# ---- encode log ---------------------------------------------------------------------------------------------------

def test_encode_log_appends_one_line_per_encode(tmp_path, monkeypatch):
    path = tmp_path / 'encodes.jsonl'
    monkeypatch.setenv('GILDED_ECHO_ENCODE_LOG', str(path))
    encoding.log_encode('shot', encoding.LEGACY_INTERMEDIATE, 4.0, time.time())
    encoding.log_encode('mux', 'copy', 60.0, time.time())
    rows = encoding.read_encode_log(path)
    assert [(r['stage'], r['encoder'], r['seconds']) for r in rows] == [('shot', 'libx264', 4.0), ('mux', 'copy', 60.0)]
    monkeypatch.delenv('GILDED_ECHO_ENCODE_LOG')
    encoding.log_encode('shot', 'libx264', 1.0, time.time())          # unset: nothing written
    assert len(encoding.read_encode_log(path)) == 2


# ---- process lifecycle -------------------------------------------------------------------------------------------

@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_RUN_DIR', str(tmp_path))
    return tmp_path


def registry(folder):
    path = folder / lifecycle.STATE_DIR / 'processes.json'
    return json.loads(path.read_text()) if path.exists() else {}


def test_started_processes_are_registered_until_they_finish(run_dir):
    proc = lifecycle.start(['sleep', '5'])
    assert str(proc.pid) in registry(run_dir)
    lifecycle.terminate(proc, grace=2)
    lifecycle.unregister(proc)
    assert registry(run_dir) == {}


def test_run_times_out_and_stops_the_child(run_dir):
    started = time.time()
    with pytest.raises(ProductionError, match='timed out'):
        lifecycle.run(['sleep', '30'], timeout=0.5, what='sleeping')
    assert time.time() - started < 15
    assert registry(run_dir) == {}


def test_run_reports_failures(run_dir):
    with pytest.raises(subprocess.CalledProcessError):
        lifecycle.run([sys.executable, '-c', 'raise SystemExit(3)'], timeout=30, what='failing')
    assert lifecycle.run([sys.executable, '-c', 'print(42)'], timeout=30, what='ok', capture=True).stdout.strip() \
        == b'42'


def test_only_verified_processes_of_ours_are_stopped(run_dir):
    ours = lifecycle.start(['sleep', '30'])
    stranger = subprocess.Popen(['sleep', '30'])                      # same program, not registered by us
    try:
        with lifecycle._registry(run_dir) as entries:
            entries[str(stranger.pid)] = dict(started='Mon Jan  1 00:00:00 2001', executable='sleep', owner=1)
            entries['999999'] = dict(started='x', executable='sleep', owner=1)    # long gone
        stopped = lifecycle.stop_registered(run_dir)
        assert stopped == [ours.pid]
        assert ours.wait(5) is not None
        assert stranger.poll() is None                                # a recycled PID is left alone
        assert registry(run_dir) == {}
    finally:
        stranger.kill()
        stranger.wait()
        lifecycle.terminate(ours, grace=1)


def test_identity_needs_matching_start_time_and_program():
    me = lifecycle.process_identity(os.getpid())
    assert me is not None
    assert lifecycle.is_ours(os.getpid(), dict(started=me[0], executable=me[1].split()[0]))
    assert not lifecycle.is_ours(os.getpid(), dict(started='Mon Jan  1 00:00:00 2001', executable=me[1].split()[0]))
    assert not lifecycle.is_ours(os.getpid(), dict(started=me[0], executable='/usr/bin/somethingelse'))


def make_parts(folder):
    for sub in ('render', 'shorts'):
        (folder / sub).mkdir(exist_ok=True)
    (folder / 'render' / 'shot_001_x.part.mp4').write_bytes(b'x')
    (folder / 'render' / 'final.part').write_bytes(b'x')
    (folder / 'render' / 'shot_002_y.mp4').write_bytes(b'keep')
    (folder / 'shorts' / 'short_01.part.mp4').write_bytes(b'x')


def test_lock_recovers_from_a_dead_run(tmp_path):
    make_parts(tmp_path)
    dead = subprocess.Popen(['true'])
    dead.wait()
    (tmp_path / lifecycle.STATE_DIR).mkdir()
    (tmp_path / lifecycle.STATE_DIR / 'lock.json').write_text(json.dumps(dict(pid=dead.pid, started='x', step='render')))
    with lifecycle.ProductionLock(tmp_path, 'render') as lock:
        assert lock.recovered['previous_pid'] == dead.pid
        assert sorted(lock.recovered['part_files']) == ['render/final.part', 'render/shot_001_x.part.mp4',
                                                        'shorts/short_01.part.mp4']
        assert (tmp_path / 'render' / 'shot_002_y.mp4').exists()        # finished work is kept
        assert json.loads(lock.path.read_text())['pid'] == os.getpid()
    assert not lock.path.exists()


def test_lock_refuses_a_second_live_writer(tmp_path):
    other = subprocess.Popen(['sleep', '30'])
    try:
        identity = None
        for _ in range(50):
            identity = lifecycle.process_identity(other.pid)
            if identity:
                break
            time.sleep(0.05)
        (tmp_path / lifecycle.STATE_DIR).mkdir()
        (tmp_path / lifecycle.STATE_DIR / 'lock.json').write_text(
            json.dumps(dict(pid=other.pid, started=identity[0], step='render')))
        make_parts(tmp_path)
        with pytest.raises(ProductionError, match='another studio process'):
            lifecycle.ProductionLock(tmp_path, 'shorts').acquire()
        assert (tmp_path / 'render' / 'shot_001_x.part.mp4').exists()  # never touch a live run's files
    finally:
        other.kill()
        other.wait()


def test_sigterm_unwinds_like_ctrl_c():
    code = ('import os, signal, time, lifecycle\n'
            'lifecycle.install_signal_handlers()\n'
            'try:\n'
            '    os.kill(os.getpid(), signal.SIGTERM)\n'
            '    time.sleep(5)\n'
            'except lifecycle.Cancelled:\n'
            '    print("cancelled")\n')
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=30,
                         cwd=Path(__file__).resolve().parents[1])
    assert out.stdout.strip() == 'cancelled'


# ---- monitoring and usage ----------------------------------------------------------------------------------------

def test_tree_usage_counts_this_process_and_its_children():
    child = subprocess.Popen(['sleep', '5'])
    try:
        rss, cpu, count = monitor.tree_usage(os.getpid())
        assert rss > 1 and count >= 2 and cpu >= 0
    finally:
        child.kill()
        child.wait()


def test_monitor_samples_in_the_background():
    with monitor.Monitor(interval=0.05) as watch:
        sum(i * i for i in range(300_000))
        time.sleep(0.2)
    summary = watch.summary()
    assert summary['samples'] >= 2 and summary['peak_rss_mb'] > 1


def test_memory_wait_never_blocks_when_idle(monkeypatch):
    monkeypatch.setattr(monitor, 'available_memory_gb', lambda: 0.1)
    assert monitor.wait_for_memory(4.0, busy=False) == 0.0
    assert monitor.wait_for_memory(4.0, busy=True, poll=0.01, limit=0.05) >= 0.05


def test_subtitled_chapters_and_their_captions_count_as_render_cache():
    names = ['chapter_00.mp4', 'chapter_00_sub.mp4', 'chapter_00.srt', 'chapter_09_sub.key', 'chapter_09.srt',
             'chapter_09_sub.mp4', 'chapters.txt', 'final_chapters.txt']
    assert usage.stale_render_files(names, set(), chapters=9) == ['chapter_09.srt', 'chapter_09_sub.key',
                                                                 'chapter_09_sub.mp4']


def test_stage_times_record_cpu_memory_and_cancellations():
    log = [dict(step='render', status='ok', seconds=100.0, cpu_seconds=400.0, peak_rss_mb=900, profile='balanced'),
           dict(step='render', status='cancelled', seconds=10.0, cpu_seconds=30.0, peak_rss_mb=500, profile='eco')]
    render = usage.stage_times(log)['render']
    assert (render['cancelled'], render['failed'], render['cpu_seconds'], render['peak_rss_mb'], render['profile']) \
        == (1, 0, 430.0, 900, 'eco')


# ---- vision checks ------------------------------------------------------------------------------------------------

from PIL import Image                                                  # noqa: E402

from src import visual_quality                                         # noqa: E402

VERDICT = dict(description='a portrait', relevance_score=80, quality_score=70, contains_people=True,
               is_texture_or_background=False, is_book_cover=False, is_historically_appropriate=True, reason='fits')


class FakeOllama:
    def __init__(self):
        self.chats, self.unloads = [], []

    def chat(self, **kwargs):
        self.chats.append(kwargs)
        return type('R', (), {'message': type('M', (), {'content': json.dumps(VERDICT)})()})()

    def generate(self, model, keep_alive):
        self.unloads.append((model, keep_alive))


def picture(path, size=(1280, 720), seed=1, noise=0):
    rng = random.Random(seed)
    image = Image.new('RGB', (16, 9))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(16 * 9)])
    image = image.resize(size, Image.Resampling.BICUBIC)
    if noise:
        image.putpixel((0, 0), (noise, noise, noise))
    image.save(path, quality=90)
    return path


def evaluator(tmp_path, client):
    return visual_quality.VisualQualityEvaluator(model='gemma3:4b', host='http://x', cache_dir=tmp_path / 'vision',
                                                 keep_alive='1m', client=client)


def test_verdicts_are_cached_on_disk_across_runs(tmp_path):
    image = picture(tmp_path / 'a.jpg')
    client = FakeOllama()
    first = evaluator(tmp_path, client)
    assert first.evaluate(image, 'Nokia sold phones', 'nokia phone').relevance_score == 80
    assert len(client.chats) == 1 and client.chats[0]['keep_alive'] == '1m'
    again = evaluator(tmp_path, client)                                # a later run, same picture and line
    again.evaluate(image, 'Nokia sold phones', 'nokia phone')
    assert len(client.chats) == 1 and again.stats['cache_hits'] == 1 and again.stats['model_calls'] == 0
    again.evaluate(image, 'A different line', 'nokia phone')           # the verdict depends on the narration
    assert len(client.chats) == 2
    entries = list((tmp_path / 'vision').rglob('*.json'))
    assert len(entries) == 2 and str(tmp_path) not in entries[0].read_text()   # no machine paths in the cache


def test_a_new_prompt_version_or_model_misses_the_cache(tmp_path, monkeypatch):
    image = picture(tmp_path / 'a.jpg')
    client = FakeOllama()
    evaluator(tmp_path, client).evaluate(image, 'line', 'query')
    monkeypatch.setattr(visual_quality, 'PROMPT_VERSION', visual_quality.PROMPT_VERSION + 1)
    evaluator(tmp_path, client).evaluate(image, 'line', 'query')
    assert len(client.chats) == 2


def test_resized_copies_reuse_the_verdict_within_a_shot(tmp_path):
    client = FakeOllama()
    judge = evaluator(tmp_path, client)
    judge.evaluate(picture(tmp_path / 'big.jpg', (1920, 1080)), 'line', 'query')
    judge.evaluate(picture(tmp_path / 'small.jpg', (1280, 720)), 'line', 'query')       # same picture, other size
    assert len(client.chats) == 1 and judge.stats['duplicate_hits'] == 1
    judge.evaluate(picture(tmp_path / 'other.jpg', seed=2), 'line', 'query')          # a different picture
    assert len(client.chats) == 2


def test_flat_and_tiny_pictures_are_rejected_without_the_model(tmp_path):
    client = FakeOllama()
    judge = evaluator(tmp_path, client)
    Image.new('RGB', (1280, 720), (90, 90, 90)).save(tmp_path / 'flat.png')
    assert judge.evaluate(tmp_path / 'flat.png', 'line', 'q').reason == 'Nearly uniform image'
    assert judge.evaluate(picture(tmp_path / 'tiny.jpg', (320, 180)), 'line', 'q').relevance_score == 0
    assert client.chats == [] and judge.stats['basic_rejections'] == 2


def test_the_model_is_unloaded_only_if_it_was_used(tmp_path):
    client = FakeOllama()
    judge = evaluator(tmp_path, client)
    assert judge.release() is False and client.unloads == []
    judge.evaluate(picture(tmp_path / 'a.jpg'), 'line', 'q')
    assert judge.release() is True and client.unloads == [('gemma3:4b', 0)]


def test_the_client_is_created_lazily(tmp_path):
    judge = visual_quality.VisualQualityEvaluator(cache_dir=tmp_path)
    assert judge._client is None and judge.model == settings.get().vision_model


# ---- benchmark report ---------------------------------------------------------------------------------------------

import benchmark                                                       # noqa: E402


def write_log(root, rows):
    (root / 'encodes.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))


def test_encode_summary_counts_generations(tmp_path):
    write_log(tmp_path, [dict(stage='shot', encoder='hevc_videotoolbox', seconds=100.0),
                         dict(stage='chapter', encoder='hevc_videotoolbox', seconds=100.0),
                         dict(stage='final', encoder='hevc_videotoolbox', seconds=100.0),
                         dict(stage='mux', encoder='copy', seconds=100.0)])
    summary = benchmark.encode_summary(tmp_path, 100.0)
    assert summary['encoded_per_output_second'] == 3.0 and summary['lossy_generations_in_deliverable'] == 2
    write_log(tmp_path, [dict(stage='shot', encoder='libx264', seconds=100.0),
                         dict(stage='chapter', encoder='libx264', seconds=100.0),
                         dict(stage='final', encoder='libx264', seconds=100.0)])
    assert benchmark.encode_summary(tmp_path, 100.0)['lossy_generations_in_deliverable'] == 3


def test_report_renders_with_failed_and_reference_runs():
    monitor_row = dict(peak_cpu_percent=800.0, peak_rss_mb=2048.0, peak_gpu_percent=None)
    ok = dict(config='legacy', exit_code=0, wall_seconds=600.0, cpu_seconds=3000.0, monitor=monitor_row,
              streams=dict(video_codec='h264', tag='avc1', size_bytes=400e6, video_bitrate_mbps=13.0,
                           start_offset_ms=0.0, end_offset_ms=-10.0),
              decode=dict(errors=0, frames=7432), encodes=dict(encoded_per_output_second=3.0,
                                                               lossy_generations_in_deliverable=3),
              subtitles=dict(cues_visible=24, cues_sampled=24, gaps_with_text=0, gaps_sampled=8),
              quality=dict(vmaf_mean=92.1, vmaf_p1=85.0, vmaf_min=80.0, ssim_mean=0.98, psnr_y_mean=40.1,
                           per_chapter=[dict(vmaf_mean=92.0, vmaf_min=80.0)]))
    report = dict(name='t', date='2026-12-10', cooldown_seconds=90,
                  machine=dict(cpu='Apple M4 Pro', cores=14, memory_gb=24, ffmpeg='ffmpeg version 8'),
                  inputs=dict(script='s.json', chapters='0-1', output_seconds=247.7, shots=30),
                  runs=[ok, dict(config='eco', exit_code=1, wall_seconds=5.0, cpu_seconds=1.0, monitor=monitor_row)],
                  ai=None)
    text = benchmark.markdown(report)
    assert '| legacy | 600 s | 3000 s | 12.11 |' in text and '92.10' in text
    assert '**Failed runs:** eco' in text

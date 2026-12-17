import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import BaseModel

import encoding
import lifecycle
import settings
from errors import ProductionError


def test_performance_encoders_and_filters_have_a_budget():
    config = settings.load({'GILDED_ECHO_PROFILE': 'performance'})
    plan = settings.resources(config, cores=14, memory_gb=24)
    assert plan.encoder_threads == plan.filter_threads == 3
    assert plan.encoder_threads * plan.render_jobs <= 14


def test_failed_h264_probe_falls_back_instead_of_assuming_hevc_implies_h264(monkeypatch):
    monkeypatch.setattr(encoding, 'APPLE_SILICON', True)
    monkeypatch.setattr(encoding, 'works', lambda ffmpeg, name, quality: name == 'hevc_videotoolbox')
    config = settings.load({'GILDED_ECHO_FINAL_CODEC': 'h264'})
    assert encoding.plan(config).final.name == 'libx264'


def test_lock_is_atomic_even_for_two_objects_in_one_process(tmp_path):
    with lifecycle.ProductionLock(tmp_path, 'render'):
        with pytest.raises(ProductionError, match='another studio process'):
            lifecycle.ProductionLock(tmp_path, 'render').acquire()
    with lifecycle.ProductionLock(tmp_path, 'render'):
        pass


def test_final_partial_export_is_cleaned_without_removing_deliverable(tmp_path):
    (tmp_path / 'movie.part.mp4').write_bytes(b'partial')
    (tmp_path / 'movie.mp4').write_bytes(b'complete')
    lifecycle.remove_part_files(tmp_path)
    assert not (tmp_path / 'movie.part.mp4').exists()
    assert (tmp_path / 'movie.mp4').read_bytes() == b'complete'


def test_hung_rawvideo_consumer_is_stopped(monkeypatch):
    monkeypatch.setattr(settings, 'ffmpeg_timeout', lambda seconds: 0.1)
    proc = lifecycle.start([sys.executable, '-c', 'import time; time.sleep(30)'], stdin=subprocess.PIPE)
    with pytest.raises(ProductionError, match='timed out'):
        encoding.feed(proc, lambda n: b'x' * 1024 * 1024, 2)
    assert proc.poll() is not None
    lifecycle.unregister(proc)


def test_structured_responses_are_cached_and_schema_checked(tmp_path, monkeypatch):
    from src.llm import LocalLLM
    monkeypatch.setenv('GILDED_ECHO_CACHE_ROOT', str(tmp_path))
    settings.get.cache_clear()
    class Result(BaseModel):
        answer: int
    class Fake:
        def __init__(self):
            self.calls = []
        def chat(self, **kw):
            self.calls.append(kw)
            return type('Response', (), {'message': type('Message', (), {'content': '{"answer":42}'})()})()
    try:
        first = LocalLLM(model='test')
        client = Fake()
        first.client = client
        assert first.generate_structured('system', 'question', Result).answer == 42
        second = LocalLLM(model='test')
        second.client = client
        assert second.generate_structured('system', 'question', Result).answer == 42
        assert len(client.calls) == 1 and second.stats['cache_hits'] == 1
        assert client.calls[0]['keep_alive'] == 0
        second.generate_structured('system', 'different question', Result)
        assert len(client.calls) == 2
    finally:
        settings.get.cache_clear()


def test_duplicate_downloads_share_bytes_but_keep_their_names(tmp_path, monkeypatch):
    import asset_cache
    monkeypatch.setenv('GILDED_ECHO_CACHE_ROOT', str(tmp_path / 'cache'))
    settings.get.cache_clear()
    try:
        a, b = tmp_path / 'provider-a.raw', tmp_path / 'provider-b.raw'
        a.write_bytes(b'identical download')
        b.write_bytes(b'identical download')
        asset_cache.intern(a)
        asset_cache.intern(b)
        assert a.exists() and b.exists() and os.path.samefile(a, b)
        replacement = tmp_path / 'replacement.part'
        replacement.write_bytes(b'new download')
        replacement.replace(a)
        assert b.read_bytes() == b'identical download'
    finally:
        settings.get.cache_clear()


def test_legacy_stream_copy_does_not_gain_an_encoder(monkeypatch):
    import media_process
    monkeypatch.setattr(settings, 'get', lambda: settings.load({'GILDED_ECHO_PROFILE': 'eco'}))
    command = media_process.prepare(['ffmpeg', '-i', 'input.mp4', '-c', 'copy', 'output.mp4'])
    assert '-c:v' not in command and command[-3:] == ['-c', 'copy', 'output.mp4']


def test_music_loops_short_tracks_without_large_repeated_concatenations(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf
    import studio
    from types import SimpleNamespace
    samples = np.full((4800, 2), 0.25, dtype=np.float32)
    monkeypatch.setattr(lifecycle, 'run', lambda *a, **kw: SimpleNamespace(stdout=samples.tobytes()))
    result = studio.music_bed(['fake.wav'], 1.0, tmp_path / 'bed.wav')
    audio, rate = sf.read(result)
    assert rate == 48000 and audio.shape == (48000, 2)
    assert np.allclose(audio, 0.25, atol=1 / 32768)


def test_model_release_is_idempotent_and_can_follow_a_later_inference(tmp_path):
    from tests.test_performance import FakeOllama, picture
    from src.visual_quality import VisualQualityEvaluator
    client = FakeOllama()
    judge = VisualQualityEvaluator(client=client, cache_dir=tmp_path / 'cache')
    path = picture(tmp_path / 'photo.jpg')
    judge.evaluate(path, 'context', 'query')
    assert judge.release() is True
    assert judge.release() is False
    assert len(client.unloads) == 1
    judge.evaluate(path, 'new context', 'query')
    assert judge.release() is True
    assert len(client.unloads) == 2


def test_benchmark_timeout_cannot_be_reported_as_a_success(tmp_path, monkeypatch):
    import benchmark
    from types import SimpleNamespace
    popen = subprocess.Popen
    monkeypatch.setattr(benchmark.subprocess, 'Popen', lambda *a, **kw: popen(
        [sys.executable, '-c', 'import time; time.sleep(30)'],
        start_new_session=True, stdout=kw['stdout'], stderr=kw['stderr']))
    class Watch:
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            pass
        def summary(self):
            return {}
    monkeypatch.setattr(benchmark.monitor, 'Monitor', lambda **kw: Watch())
    result = benchmark.render('balanced', tmp_path, tmp_path, 'test', timeout=0.01)
    assert result['timed_out'] is True and result['exit_code'] == 124


def test_encoder_and_filter_limits_can_be_tuned_independently():
    config = settings.load({'GILDED_ECHO_THREADS': '4', 'GILDED_ECHO_ENCODER_THREADS': '2',
                            'GILDED_ECHO_FILTER_THREADS': '1'})
    res = settings.resources(config, cores=14, memory_gb=24)
    assert (res.frame_threads, res.encoder_threads, res.filter_threads) == (4, 2, 1)


def test_interrupted_audio_write_preserves_committed_audio(tmp_path, monkeypatch):
    import studio
    target = tmp_path / 'beat.wav'
    target.write_bytes(b'previous audio')
    def interrupted(path, *args):
        Path(path).write_bytes(b'partial audio')
        raise KeyboardInterrupt
    monkeypatch.setattr(studio.sf, 'write', interrupted)
    with pytest.raises(KeyboardInterrupt):
        studio.write_audio_atomic(target, [], 24000)
    assert target.read_bytes() == b'previous audio'
    assert not list(tmp_path.glob('*.part.wav'))


def test_audio_checkpoint_parts_are_removed_without_touching_beats(tmp_path):
    beats = tmp_path / 'beats'
    beats.mkdir()
    (beats / 'beat_0001.part.wav').write_bytes(b'partial')
    (beats / 'beat_0001.wav').write_bytes(b'committed')
    lifecycle.remove_part_files(tmp_path)
    assert not (beats / 'beat_0001.part.wav').exists()
    assert (beats / 'beat_0001.wav').read_bytes() == b'committed'


def test_voice_releases_inference_capacity_when_synthesis_fails(tmp_path, monkeypatch):
    import inference
    import studio
    monkeypatch.setenv('GILDED_ECHO_CACHE_ROOT', str(tmp_path / 'cache'))
    settings.get.cache_clear()
    def fail(*args):
        raise RuntimeError('synthesis failure')
    monkeypatch.setattr(studio, '_step_voice', fail)
    monkeypatch.setattr(inference, 'release_unused_memory', lambda: None)
    try:
        with pytest.raises(RuntimeError, match='synthesis failure'):
            studio.step_voice({}, tmp_path)
        with inference.local_slot(timeout=0.1):
            pass
    finally:
        settings.get.cache_clear()


def test_voice_language_changes_invalidate_only_the_affected_cache():
    import studio
    old = studio.digest(['Hello', 'bm_george', 0.95])
    assert studio.voice_cache_key('Hello', 'bm_george', 0.95) == old
    assert studio.voice_cache_key('Hello', 'bm_george', 0.95, 'a') != old


def test_corrupted_voice_cache_is_a_miss_instead_of_stopping_production(tmp_path):
    import studio
    wav, meta = tmp_path / 'beat.wav', tmp_path / 'beat.json'
    meta.write_text(json.dumps({'key':'key','words':[]}))
    wav.write_bytes(b'interrupted old WAV')
    assert studio.cached_voice(wav, meta, 'key') is None
    meta.write_text('broken JSON')
    assert studio.cached_voice(wav, meta, 'key') is None

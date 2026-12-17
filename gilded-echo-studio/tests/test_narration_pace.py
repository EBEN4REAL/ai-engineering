"""Pitch-preserving duration correction must reuse inference and retime consumers."""
import hashlib
import json
import shutil

import numpy as np
import pytest
import soundfile as sf

import settings
import studio
from production.preflight import _configuration


def test_target_duration_reuses_voice_preserves_pitch_and_retimes_captions(tmp_path, monkeypatch):
    if not shutil.which(settings.get().ffmpeg):
        pytest.skip('FFmpeg unavailable')
    from compliance import registry, runtime, provenance
    monkeypatch.setattr(registry, 'check_model', lambda *a, **k: None)
    monkeypatch.setattr(runtime, 'record_software_environment', lambda: None)
    monkeypatch.setattr(provenance, 'runtime_use', lambda *a, **k: None)
    monkeypatch.setattr(provenance, 'cached_voice_revisions', lambda *a: ('model-revision', 'voice-revision'))
    monkeypatch.setattr(studio.financial, 'cache_hit', lambda *a, **k: None)
    monkeypatch.setattr(studio.financial, 'check', lambda: None)
    monkeypatch.delenv('GILDED_ECHO_RUN_DIR', raising=False)
    monkeypatch.setattr(studio, 'synthesize', lambda *a: pytest.fail('Cached narration must not repeat inference'))
    text = 'One two three four.'
    folder = tmp_path / 'beats'; folder.mkdir()
    path = folder / 'beat_0000.wav'
    sf.write(path, 0.2 * np.sin(2 * np.pi * 440 * np.arange(8 * studio.RATE) / studio.RATE), studio.RATE)
    words = [dict(text=w, start=float(i), end=float(i) + 0.8) for i, w in enumerate(text.split())]
    meta = folder / 'beat_0000.json'
    meta.write_text(json.dumps(dict(key=studio.voice_cache_key(text, 'bm_george', 1.0), words=words)))
    original = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (path, meta)]
    script = dict(slug='test', title='Test', speed=1.0, target_duration_seconds=10,
                  chapters=[dict(title='A', card=False, beats=[dict(text=text, pause=0.3, visual={'graphic': {'type': 'title', 'text': 'ONE'}})])])
    studio._step_voice(script, tmp_path)
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in (path, meta)] == original
    audio, rate = sf.read(tmp_path / 'narration.wav')
    assert abs(len(audio) / rate - 10) < 0.002
    # A raw playback-rate change would move 440 Hz to about 532 Hz.
    spectrum = np.abs(np.fft.rfft(audio[rate:2 * rate]))
    assert abs(np.argmax(spectrum) - 440) < 3
    timeline = json.loads((tmp_path / 'timeline.json').read_text())
    tl = timeline['beats'][0]; tempo = timeline['source_tempo']
    assert tempo == pytest.approx(1.21)
    assert tl['start'] == pytest.approx(studio.LEAD / tempo, abs=1e-6)
    assert studio.beat_words(tl, tmp_path)[1]['start'] == pytest.approx(1 / tempo)
    shot = dict(start=tl['start'], end=tl['end'], beats=[0])
    assert studio.shot_words(shot, timeline, tmp_path)[1]['start'] == pytest.approx(1 / tempo)
    assert '00:00:00,661' in (tmp_path / 'captions.srt').read_text()
    assert not list(tmp_path.glob('*.part.wav'))


@pytest.mark.parametrize('target', [True, 0, -1, float('nan'), float('inf'), 3601, '720'])
def test_invalid_target_duration_fails_preflight(target):
    script = dict(slug='test', title='Test', target_duration_seconds=target,
                  chapters=[dict(beats=[dict(text='Narration.')])])
    with pytest.raises(ValueError, match='target_duration_seconds'):
        _configuration(script)


def test_legacy_timeline_word_times_remain_unchanged(tmp_path):
    (tmp_path / 'beats').mkdir()
    (tmp_path / 'beats/beat_0000.json').write_text(json.dumps({'words': [{'text': 'Word', 'start': 1.0, 'end': 2.0}]}))
    assert studio.beat_words({'index': 0}, tmp_path) == [{'text': 'Word', 'start': 1.0, 'end': 2.0}]

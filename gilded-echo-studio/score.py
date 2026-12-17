"""Original documentary score, synthesized in numpy and timed to the narration.

Each chapter gets a section in a mood (its own chord progression and instrumentation); sections
cross-fade at chapter boundaries, with a riser into and a low impact on every chapter card,
and a soft hit under date/counter/title graphics. Everything is generated here, so the music is
generated without imported samples. Originality, authorship and any third-party rights still require review.

Content-specific plans select style, chapter moods, tempo, harmony and musical motifs.
The same film/settings reproduce the same score; retries reuse its verified WAV.
See docs/BACKGROUND_MUSIC.md for automatic selection and editorial overrides.
"""
import math

import numpy as np

SR = 48000
NOTE = {'C': 0, 'C#': 1, 'Db': 1, 'D': 2, 'D#': 3, 'Eb': 3, 'E': 4, 'F': 5, 'F#': 6, 'Gb': 6, 'G': 7, 'G#': 8,
        'Ab': 8, 'A': 9, 'A#': 10, 'Bb': 10, 'B': 11}
QUALITY = {'m': (0, 3, 7), '': (0, 4, 7), 'sus2': (0, 2, 7), 'sus4': (0, 5, 7)}
# chords per mood (each lasts two bars) and the level of every layer (0..1)
MOODS = {
    'hook':     dict(chords='Dm Bb Gm A', pad=0.9, bass=0.9, pulse=0.35, ticks=0.8, piano=0.0, bright=0.25),
    'curious':  dict(chords='Dm F C Bb', pad=0.7, bass=0.6, pulse=0.3, ticks=0.0, piano=0.8, bright=0.45),
    'build':    dict(chords='Dm Bb F A', pad=0.8, bass=0.8, pulse=0.75, ticks=0.45, piano=0.35, bright=0.5, ramp=True),
    'crisis':   dict(chords='Dm Dm Bb A', pad=0.9, bass=1.0, pulse=1.0, ticks=0.9, piano=0.0, bright=0.7),
    'struggle': dict(chords='Gm Dm Bb A', pad=0.85, bass=0.9, pulse=0.8, ticks=0.4, piano=0.3, bright=0.55),
    'somber':   dict(chords='Dm Bb Gm Dm', pad=0.75, bass=0.6, pulse=0.0, ticks=0.0, piano=0.9, bright=0.2),
    'resolve':  dict(chords='F C Dm Bb', pad=0.75, bass=0.6, pulse=0.25, ticks=0.0, piano=0.85, bright=0.6),
}
PROGRESSIONS={
    'hook':('Dm Bb Gm A','Am F Dm E','Em C Am B'),
    'curious':('Dm F C Bb','Am C G F','Em G D C'),
    'build':('Dm Bb F A','Am F C E','Em C G B'),
    'crisis':('Dm Dm Bb A','Am F Dm E','Em Em C B'),
    'struggle':('Gm Dm Bb A','Dm Am F E','Am Em C B'),
    'somber':('Dm Bb Gm Dm','Am F Dm Am','Em C Am Em'),
    'resolve':('F C Dm Bb','C G Am F','G D Em C'),
}
STYLES={
    'cinematic':dict(pad=1,bass=1,pulse=0.85,piano=0.8,ticks=0.65,bright=1,room=3.4),
    'investigative':dict(pad=0.65,bass=0.8,pulse=0.9,piano=1,ticks=0.8,bright=0.85,room=2.2),
    'reflective':dict(pad=0.75,bass=0.4,pulse=0.15,piano=1.2,ticks=0.1,bright=0.7,room=3.6),
    'uplifting':dict(pad=0.75,bass=0.7,pulse=0.65,piano=1.1,ticks=0.1,bright=1.25,room=2.5),
    'ambient':dict(pad=1,bass=0.45,pulse=0.18,piano=0.35,ticks=0,bright=0.6,room=4),
}


def hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def chord_notes(name):
    root = name[:2] if len(name) > 1 and name[1] in '#b' else name[:1]
    quality = name[len(root):]
    return NOTE[root], QUALITY[quality]


def spectral_filter(x, low=None, high=None, order=2):
    """Zero-phase low/high-pass in the frequency domain (x: samples or samples x channels)."""
    n = len(x)
    spectrum = np.fft.rfft(x, axis=0)
    f = np.fft.rfftfreq(n, 1 / SR)
    gain = np.ones_like(f)
    if low:
        gain /= np.sqrt(1 + (f / low) ** (2 * order))
    if high:
        ratio = (f / high) ** (2 * order)
        gain *= np.sqrt(ratio / (1 + ratio))
    if x.ndim > 1:
        gain = gain[:, None]
    return np.fft.irfft(spectrum * gain, n, axis=0)


def convolve(x, ir):
    size = 1 << int(math.ceil(math.log2(len(x) + len(ir))))
    out = np.empty((len(x) + len(ir) - 1, 2))
    for c in range(2):
        out[:, c] = np.fft.irfft(np.fft.rfft(x[:, c], size) * np.fft.rfft(ir[:, c], size), size)[:len(out)]
    return out


def impulse(seconds, rng, tone=5000):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    ir = rng.normal(size=(n, 2)) * np.exp(-6.9 * t / seconds)[:, None]
    ir = spectral_filter(ir, low=tone)
    ir[:int(0.02 * SR)] = 0                                       # pre-delay
    return ir / np.sqrt((ir ** 2).sum() / 2)


def reverb(x, rng, seconds=3.2, mix=0.35):
    wet = convolve(x, impulse(seconds, rng))[:len(x)]
    return x * (1 - mix * 0.5) + wet * mix * 0.35


def envelope(n, attack, release):
    env = np.ones(n)
    a, r = min(int(attack * SR), n // 2), min(int(release * SR), n // 2)
    env[:a] = np.sin(np.linspace(0, math.pi / 2, a)) ** 2
    env[n - r:] = np.cos(np.linspace(0, math.pi / 2, r)) ** 2
    return env


def saw(freq, n, phase):
    ph = (phase + freq * np.arange(n) / SR) % 1.0
    return 2 * ph - 1


def pan(mono, position):
    """position 0 = left, 1 = right (equal power)."""
    return np.stack([mono * math.cos(position * math.pi / 2), mono * math.sin(position * math.pi / 2)], axis=1)


def add(target, start, clip):
    if start >= len(target):
        return
    end = min(len(target), start + len(clip))
    target[start:end] += clip[:end - start]


# ---------------------------------------------------------------- instruments

def pad_layer(n, chords, chord_len, rng):
    out = np.zeros((n, 2))
    for k in range(math.ceil(n / chord_len)):
        root, quality = chord_notes(chords[k % len(chords)])
        base = 48 + root if root < 6 else 36 + root                   # keep roots near D3
        voicing = [base, base + quality[2], base + 12 + quality[1], base + 12, base + 19 + (quality[2] - 7)]
        seg = chord_len + int(2.5 * SR)
        env = envelope(seg, 1.6, 2.6)
        start = k * chord_len
        for m, note in enumerate(voicing):
            for cents, position in ((-7, 0.15), (0, 0.5), (6, 0.85)):
                tone = saw(hz(note) * 2 ** (cents / 1200), seg, rng.random())
                level = 0.11 if m < 2 else 0.08
                add(out, start, pan(tone * env * level, position))
    lfo = 1 + 0.12 * np.sin(2 * math.pi * 0.07 * np.arange(n) / SR)
    return out * lfo[:, None]


def bass_layer(n, chords, chord_len):
    out = np.zeros((n, 2))
    for k in range(math.ceil(n / chord_len)):
        root, _ = chord_notes(chords[k % len(chords)])
        midi = 36 + root if root < 6 else 24 + root                   # G1 (49 Hz) .. F2 (87 Hz)
        seg = chord_len + int(1.5 * SR)
        t = np.arange(seg) / SR
        f = hz(midi)
        tone = (np.sin(2 * math.pi * f * t) * 0.7 + np.sin(2 * math.pi * f * 2 * t) * 0.22 +
                np.sin(2 * math.pi * f * 3 * t) * 0.07)
        add(out, k * chord_len, pan(tone * envelope(seg, 0.8, 1.5) * 0.28, 0.5))
    return out


def pulse_layer(n, chords, chord_len, beat, rng):
    out = np.zeros((n, 2))
    eighth = beat / 2
    patterns = ((0,0,7,0,0,12,7,0),(0,7,0,12,0,7,12,7),
                (0,0,12,7,0,7,0,12),(0,12,7,0,7,0,12,0))
    pattern = patterns[int(rng.integers(len(patterns)))]
    count = int(n / (eighth * SR))
    note_len = int(eighth * SR * 0.95)
    t = np.arange(note_len) / SR
    pluck = np.exp(-t * 9.0)
    for k in range(count):
        start = int(k * eighth * SR)
        root, quality = chord_notes(chords[(start // chord_len) % len(chords)])
        midi = 48 + root if root < 6 else 36 + root                   # G2 .. F3, above the bass
        accent = 1.25 if k % 8 == 0 else (1.0 if k % 2 == 0 else 0.8)
        f = hz(midi + pattern[k % 8])
        tone = saw(f, note_len, 0) * 0.6 + np.sign(np.sin(2 * math.pi * f * 1.003 * t)) * 0.25
        add(out, start, pan(tone * pluck * accent * 0.2, 0.42 if k % 2 else 0.58))
    return spectral_filter(out, low=850, order=3)


def ticks_layer(n, beat, rng):
    out = np.zeros((n, 2))
    click = rng.normal(size=int(0.03 * SR)) * np.exp(-np.arange(int(0.03 * SR)) / SR * 260)
    tick = spectral_filter(click, high=4200)
    tock = spectral_filter(spectral_filter(click, high=1800), low=3200)
    for k in range(int(n / (beat * SR))):
        clip = tick if k % 2 == 0 else tock * 1.3
        add(out, int(k * beat * SR), pan(clip * 0.16, 0.35 if k % 2 == 0 else 0.65))
    return out


def piano_note(midi, seconds, velocity, rng):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    f = hz(midi)
    x = np.zeros(n)
    for h in range(1, 11):
        fh = h * f * math.sqrt(1 + 0.0004 * h * h)
        if fh > 12000:
            break
        decay = 0.9 + 0.7 * h
        x += (1 / h ** 1.4) * np.sin(2 * math.pi * fh * t + rng.random() * 6.28) * (
            0.65 * np.exp(-decay * t) + 0.35 * np.exp(-decay * 0.25 * t))
    x *= np.minimum(1, t / 0.004) * velocity
    x[-int(0.3 * SR):] *= np.linspace(1, 0, int(0.3 * SR))
    return x


def piano_layer(n, chords, chord_len, beat, rng):
    out = np.zeros((n, 2))
    patterns=(((0,2,1.0),(3,1,0.75),(4,0,0.85),(6,1,0.7)),
              ((0,0,0.9),(2,2,0.75),(5,1,0.85),(7,2,0.65)),
              ((0,1,0.85),(2.5,0,0.75),(4,2,1.0),(6.5,1,0.7)))
    steps=patterns[int(rng.integers(len(patterns)))]  # (beat, chord tone, velocity)
    for k in range(math.ceil(n / chord_len)):
        root, quality = chord_notes(chords[k % len(chords)])
        tones = sorted(60 + (root + q) % 12 for q in quality)
        tones = [x + 12 if x < 64 else x for x in tones]
        for b, idx, vel in steps:
            start = k * chord_len + int(b * beat * SR)
            if start >= n:
                continue
            note = piano_note(tones[idx % len(tones)], 4.5, vel * (0.9 + 0.2 * rng.random()), rng)
            add(out, start, pan(note * 0.16, 0.3 + 0.4 * rng.random()))
    return out


def impact(rng, strength=1.0):
    n = int(4.0 * SR)
    t = np.arange(n) / SR
    freq = 32 + 55 * np.exp(-t * 6)
    boom = np.sin(2 * math.pi * np.cumsum(freq) / SR) * np.exp(-t * 1.6)
    hit = spectral_filter(rng.normal(size=n) * np.exp(-t * 18), low=1800) * 0.5
    x = pan((boom * 0.9 + hit) * strength, 0.5)
    return reverb(x, rng, seconds=2.8, mix=0.5)


def riser(rng, seconds=2.6):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    noise = rng.normal(size=(n, 2))
    dark, bright = spectral_filter(noise, low=700), spectral_filter(noise, high=2500, low=9000)
    mix = (t / seconds)[:, None] ** 2
    swell = (dark * (1 - mix) + bright * mix) * ((t / seconds) ** 2.2)[:, None]
    return swell * 0.12


# ---------------------------------------------------------------- assembly

def section(mood, seconds, tempo, rng, *, style='cinematic', transpose=0, energy=0.65):
    spec = dict(MOODS[mood])
    palette=STYLES[style]
    for name in ('pad','bass','pulse','piano','ticks'):
        spec[name]*=palette[name]*(0.5+energy if name in ('pulse','ticks') else 0.8+0.3*energy)
    spec['bright']*=palette['bright']
    n = int(seconds * SR)
    beat = 60 / tempo
    chord_len = int(8 * beat * SR)                                    # two bars of 4/4
    choices=PROGRESSIONS[mood]
    chords=choices[int(rng.integers(len(choices)))].split()
    names=('C','C#','D','D#','E','F','F#','G','G#','A','A#','B')
    def shifted(name):
        root=name[:2] if len(name)>1 and name[1] in '#b' else name[:1]
        return names[(NOTE[root]+transpose)%12]+name[len(root):]
    chords=[shifted(name) for name in chords]
    pad = pad_layer(n, chords, chord_len, rng)
    pad = spectral_filter(pad, low=500 + 1600 * spec['bright'], order=2)
    mix = pad * spec['pad']
    if spec['piano']:
        mix += piano_layer(n, chords, chord_len, beat, rng) * spec['piano']
    if spec['ticks']:
        mix += ticks_layer(n, beat, rng) * spec['ticks']
    pulse = pulse_layer(n, chords, chord_len, beat, rng) * spec['pulse'] if spec['pulse'] else 0
    if spec.get('ramp') and spec['pulse']:
        pulse = pulse * np.linspace(0.25, 1.0, n)[:, None]
    mix = reverb(mix + pulse * 0.6, rng, seconds=palette['room'], mix=0.4) + pulse * 0.4
    mix += bass_layer(n, chords, chord_len) * spec['bass']
    return mix


def compose(chapter_starts, total, moods, hits=(), tempo=76, seed=1, *, style='cinematic', transpose=0, arrangements=None):
    """chapter_starts: seconds where each chapter begins; moods: one per chapter."""
    if (not math.isfinite(total) or total<=0 or not chapter_starts or len(moods)!=len(chapter_starts)
        or chapter_starts[0]!=0 or any(not math.isfinite(s) or s<0 or s>=total for s in chapter_starts)
        or any(a>=b for a,b in zip(chapter_starts,chapter_starts[1:]))):raise ValueError('invalid score timeline')
    if style not in STYLES or any(m not in MOODS for m in moods):raise ValueError('unsupported score mood/style')
    if not math.isfinite(tempo) or not 40<=tempo<=160:raise ValueError('score tempo must be between 40 and 160')
    if arrangements is not None and len(arrangements)!=len(moods):raise ValueError('one music arrangement required per chapter')
    if any(not math.isfinite(t) or t<0 or t>=total for t in hits):raise ValueError('invalid score hit timestamp')
    rng = np.random.default_rng(seed)
    out = np.zeros((int(total * SR) + SR, 2), dtype=np.float32)
    fade = 2.5
    bounds = list(chapter_starts) + [total]
    for k, mood in enumerate(moods):
        from costs import runtime as financial
        financial.check()  # installed signal handlers interrupt synthesis on cancellation
        start = max(0.0, bounds[k] - (fade if k else 0))
        end = bounds[k + 1] + (fade if k + 1 < len(moods) else 0)
        arrangement=arrangements[k] if arrangements else {}
        clip = section(mood, end - start + 0.01, arrangement.get('tempo',tempo), rng,
                       style=style,transpose=transpose,energy=arrangement.get('energy',0.65))
        env = np.ones(len(clip))
        f = min(len(clip),int(fade * SR))
        if k:
            env[:f] = np.sin(np.linspace(0, math.pi / 2, f)) ** 2
        if k + 1 < len(moods):
            env[-f:] = np.cos(np.linspace(0, math.pi / 2, f)) ** 2
        add(out, int(start * SR), (clip * env[:, None]).astype(np.float32))
    boom = impact(rng)
    soft = impact(rng, 0.45)
    swell = riser(rng)
    for k, start in enumerate(chapter_starts):
        restrained=style in ('reflective','ambient') or moods[k]=='somber'
        strength=0.18 if restrained else 0.65 if moods[k] in ('hook','crisis','build') else 0.35
        add(out, int((start + 0.6) * SR), boom.astype(np.float32) * strength)
        if k and not restrained:
            add(out, max(0, int((start + 0.6) * SR) - len(swell)), swell.astype(np.float32))
    for t in hits:
        add(out, int(t * SR), soft.astype(np.float32)*(0.2 if style in ('reflective','ambient') else 0.5))
    out = out[:int(total * SR)]
    tail = int(min(6, total / 4) * SR)
    out[-tail:] *= np.linspace(1, 0, tail)[:, None] ** 1.5
    rms = np.sqrt(np.mean(out ** 2))
    out *= 10 ** (-18 / 20) / max(rms, 1e-9)                            # about -18 dBFS RMS
    peak = np.abs(out).max()
    if peak > 0.97:
        out *= 0.97 / peak
    return out


def render(script,chapter_starts,total,root,hits=()):
    """Generate atomically, or reuse a complete checksum-bound local soundtrack."""
    import json
    import tempfile
    from pathlib import Path
    import soundfile as sf
    from compliance.provenance import atomic_json,checksum,digest,runtime_use
    from costs import runtime as financial
    from production.music import plan
    arrangement=plan(script)
    if arrangement is None:return None
    financial.check()
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    out=root/'score.wav';meta=root/'score.json'
    code_sha=checksum(__file__)
    key=digest([code_sha,arrangement,chapter_starts,total,hits])
    reused=False
    if out.is_file() and meta.is_file():
        try:
            previous=json.loads(meta.read_text());info=sf.info(out)
            reused=(isinstance(previous,dict) and previous.get('key')==key and info.frames==int(total*SR) and info.samplerate==SR
                    and info.channels==2 and previous.get('audio_sha256')==checksum(out))
        except (OSError,ValueError,RuntimeError):pass
    if not reused:
        units={'generated_audio_seconds':total}
        with financial.operation('score-programmatic','music_composition',units,metadata={'style':arrangement['style']}) as operation:
            audio=compose(chapter_starts,total,[s['mood'] for s in arrangement['sections']],hits,
                arrangement['tempo'],arrangement['seed'],style=arrangement['style'],
                transpose=arrangement['transpose_semitones'],arrangements=arrangement['sections'])
            with tempfile.NamedTemporaryFile(dir=root,prefix='score-',suffix='.part.wav',delete=False) as handle:
                part=Path(handle.name)
            try:
                sf.write(part,audio,SR,subtype='PCM_24');part.replace(out)
            finally:part.unlink(missing_ok=True)
            del audio
            operation.record(units)
        atomic_json(meta,{'key':key,'plan':arrangement,'chapter_starts':chapter_starts,'hits':list(hits),
            'moods':[s['mood'] for s in arrangement['sections']],'audio_sha256':checksum(out),
            'sample_rate':SR,'channels':2,'frames':int(total*SR),'code_sha256':code_sha})
    else:financial.cache_hit('score-programmatic','music_composition',{'generated_audio_seconds':total})
    runtime_use('music','score.py',provider_id='score-programmatic',code_sha256=code_sha,
        configuration=arrangement,audio_sha256=checksum(out))
    print(f'Score {"reused" if reused else "generated"}: {out} ({arrangement["style"]}, {len(chapter_starts)} sections)')
    return out

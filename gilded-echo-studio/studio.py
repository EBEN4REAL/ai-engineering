"""Gilded Echo Studio v3: script.json -> finished YouTube documentary.

Every narration beat (one or two sentences) is voiced separately and owns its
own visual, so pictures change exactly when the narration moves on.

Steps (run in order; each is resumable and only redoes what changed):
  voice    Kokoro TTS per beat -> timeline.json, narration.wav, captions.srt
           (captions use Kokoro's own word timestamps and the script's spelling)
  score    original content-specific music timed to the chapters (score.py); automatic by default
  visuals  one visual per shot: an original animated graphic, exact Wikimedia Commons files, or search
  review   contact sheets pairing every shot with its narration, for checking
  render   smooth Ken Burns, crossfades, chapter cards, ducked music, subtitles
  kit      YouTube upload kit (description, chapters, credits, title/thumbnail pairs, pinned comment,
           community post, end screen), attribution.json/.csv, research_manifest.json + fact_check.md,
           captions.vtt and publishing_schedule.md
  shorts   vertical Shorts cut from the finished documentary (script "shorts"), with their own upload kit
  qa       automated quality assurance: format, loudness, burned-in subtitles found in real frames, black
           bars, repeated footage, chapters, licences, research statuses, package and Shorts -> qa/qa_report.md
           and a publish gate (BLOCKED / NEEDS WORK / READY FOR HUMAN REVIEW)

  usage    usage_report.md/.json: machine time per step and storage per part of the production (pricing input)
  cost     cost_report.json/.md: metered usage, financial exposure and dated pricing assumptions
  prune    lists render-cache clips the current plan no longer uses; --apply deletes them (render/ only)

Usage: python studio.py scripts/<slug>.json voice|score|visuals|review|render|kit|shorts|qa|usage|cost|prune|all
       [--only 3,7] (visuals: re-pick these shots)  [--contact URL-or-email for Wikimedia's User-Agent]
       [--workers N] (render)  [--apply] (prune)
Every step's wall-clock time and machine are appended to production_log.json (the production performance report).
Paths, ffmpeg, fonts and the voice device come from settings.py (environment overrides); `python doctor.py` checks
that this machine can run every step.

script.json:
{
  "slug": "...", "title": "...", "voice": "bm_george", "speed": 0.95,
  "topic_terms": "regex of words that corroborate a relevant image title",
  "music": ["assets/music/track1.mp3", ...],
  "score": {"style": "auto", "energy": 0.65, "variation": 0},
  "titles": [...], "tags": [...], "summary": "description opening paragraph",
  "chapters": [{"title": "...", "card": true, "beats": [
      {"text": "Narration.", "pause": 0.3, "hold": false,
       "visual": {"commons": ["File:Exact name.jpg"], "query": "search words",
                  "description": "what should be on screen", "people": true,
                  "motion": "zoom_in|zoom_out|pan_left|pan_right|tilt_down|tilt_up|fit|print"}}]}]
}
A visual can instead be {"graphic": {"type": "date|counter|chart|quote|bars|flow|icons|title|statement|verdict|
snake|portrait", ...}} (see graphics.py); "backdrop": "File:..." inside the graphic puts a darkened picture behind
it (a "portrait" shows that photo sharp, framed, with a name label).
"crop": [left, top, right, bottom] (fractions) cuts a region out of a Commons photo, e.g. one face from a group;
"reuse": true allows a deliberate repeat of an asset already used (a callback), which is otherwise refused.
Packaging and research live in the script too: "research" (claims with sources and statuses),
"title_candidates", "thumbnail_concepts", "pinned_comment", "community_post", "end_screen", "playlist",
"related_documentaries", "publish" and "editorial_review" (subjective scorecard rows, see qa.py).
"shorts": [{"slug": "...", "beats": [first, last], "headline": "LINE ONE\nLINE TWO", "title": "...",
            "description": "..."}] cuts those beats (0-based, inclusive) into a vertical Short.
Music is generated automatically unless imported "music" tracks are supplied or "score": false disables it.
"hold": true keeps the previous beat's visual on screen (one longer shot).
"""
import argparse
import dataclasses
import os
import hashlib
import json
import math
import re
import shutil
import subprocess
import time
import urllib.parse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import encoding
import graphics
import lifecycle
from costs import runtime as financial
import manifests
import settings
from errors import ProductionError
from compliance.registry import ComplianceStop

RATE = 24000
FPS = 30
W, H = 1920, 1080
LEAD, TAIL = 0.8, 3.0          # silence before the first and after the last beat
BEAT_PAUSE, CHAPTER_PAUSE = 0.3, 1.1
CARD_LEAD = 2.8                # a chapter card gets its own moment before the narration resumes
XF = 0.5                       # crossfade between shots within a chapter
MOTIONS = ['zoom_in', 'pan_right', 'zoom_out', 'pan_left']
PUNCT = re.compile(r'^[.,;:!?…”’")\]]+$')
OPENING = re.compile(r'^[“‘"(\[$£€]+$')


def ffmpeg(*args, cwd=None, media=60.0, what='ffmpeg'):
    """Run ffmpeg, stopping it if it runs longer than a generous multiple of its media length (settings). The child is
    registered with the production, so a cancelled or crashed run stops it, and nothing else."""
    financial.check()
    lifecycle.run([settings.get().ffmpeg, '-v', 'error', '-y', *encoding.plan().filter_args(), *map(str, args)], settings.ffmpeg_timeout(media),
                  what, cwd=cwd)


def video_seconds(path):
    """Length of a file's video stream (0 when unreadable). The container's duration is not enough: a mux
    with a full-length soundtrack reports the audio's length even when the picture stops early."""
    result = subprocess.run([settings.get().ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                             'stream=duration', '-of', 'csv=p=0', str(path)], capture_output=True, text=True, timeout=30)
    try:
        return float(result.stdout.strip().splitlines()[0])
    except (IndexError, ValueError):
        return 0.0


def clip_ready(path, seconds, tolerance=0.1):
    """A cached clip is reusable only if it is complete: a render stopped by a signal can leave a valid but
    shortened file, and one short clip ends every crossfade after it (shifting the picture off the voice)."""
    return path.exists() and video_seconds(path) >= seconds - tolerance


def save_json(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(path)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def beats_of(script):
    out = []
    for ci, chapter in enumerate(script['chapters']):
        for bi, beat in enumerate(chapter['beats']):
            out.append(dict(beat, chapter=ci, first_in_chapter=bi == 0,
                            last_in_chapter=bi == len(chapter['beats']) - 1))
    return out


# ---------------------------------------------------------------- voice

def synthesize(pipeline, text, voice, speed):
    from compliance.registry import check_model
    check_model('kokoro')
    check_model('kokoro-voice-bm_george' if voice=='bm_george' else 'kokoro-voice-unspecified')
    with financial.operation('kokoro','narration',{'narration_characters':len(text), 'narration_requests':1}) as op:
        audio, words = _synthesize(pipeline,text,voice,speed)
        op.record({'narration_characters':len(text),'narration_requests':1,'narration_seconds':len(audio)/RATE})
        from compliance.provenance import runtime_use,model_revision,voice_revision
        runtime_use('model','kokoro',provider_id='kokoro-82m',revision=model_revision('kokoro'))
        runtime_use('voice',voice,provider_id='kokoro-voice-bm_george' if voice=='bm_george' else 'kokoro-voice-unspecified',revision=voice_revision(voice))
        return audio, words


def _synthesize(pipeline, text, voice, speed):
    """Kokoro audio plus word timings (seconds from the start of this text)."""
    chunks, words, offset = [], [], 0.0
    for result in pipeline(text, voice=voice, speed=speed):
        audio = np.asarray(result.audio, dtype=np.float32).reshape(-1)
        for token in result.tokens or []:
            start = None if token.start_ts is None else offset + token.start_ts
            end = None if token.end_ts is None else offset + token.end_ts
            words.append(dict(text=token.text, start=start, end=end))
        chunks.append(audio)
        offset += len(audio) / RATE
    if not chunks:
        raise RuntimeError(f'No audio for: {text[:60]}')
    return np.concatenate(chunks), words


def fill_times(words):
    """Interpolate missing token times from their neighbours."""
    known = [i for i, w in enumerate(words) if w['start'] is not None and w['end'] is not None]
    if not known:
        raise RuntimeError('Kokoro returned no word timestamps')
    for i, w in enumerate(words):
        if w['start'] is None or w['end'] is None:
            prev = max((k for k in known if k < i), default=known[0])
            nxt = min((k for k in known if k > i), default=known[-1])
            w['start'] = words[prev]['end']
            w['end'] = max(w['start'], words[nxt]['start'])
    return words


def display_words(words):
    """Attach punctuation tokens to the preceding word for subtitles."""
    out, carry = [], ''
    for w in words:
        if OPENING.match(w['text']):
            carry += w['text']
            continue
        w = dict(w, text=carry + w['text'])
        carry = ''
        if out and PUNCT.match(w['text']):
            out[-1]['text'] += w['text']
            out[-1]['end'] = max(out[-1]['end'], w['end'])
        else:
            out.append(dict(w))
    return out


WEAK_END = set('a an the of in on at to for and or but nor with by from into his her its their our your '
               'was were is are be as that this these those than then who which when where'.split())
NUMBER_WORDS = set('one two three four five six seven eight nine ten eleven twelve twenty thirty forty fifty sixty '
                   'seventy eighty ninety hundred thousand million'.split())


def chunk_cost(chunk, next_word, sentence_len, target=32, max_chars=42):
    text = ' '.join(w['text'] for w in chunk)
    last = re.sub(r'[^\w-]', '', chunk[-1]['text'].lower())
    cost = (len(text) - target) ** 2 / 100
    if len(text) > max_chars:
        cost += 60 + (len(text) - max_chars) * 5
    if len(chunk) == 1 and sentence_len > 1:
        cost += 40                                  # no one-word orphans
    if next_word is not None:
        if last in WEAK_END:
            cost += 12                              # don't end a line on "the", "of", ...
        if re.search(r'[,;:]$', chunk[-1]['text']):
            cost -= 8                               # natural pause
        nxt = re.sub(r'[^\w-]', '', next_word['text'].lower())
        if last.split('-')[-1] in NUMBER_WORDS and nxt.split('-')[0] in NUMBER_WORDS:
            cost += 30                              # keep "eight hundred" together
    return cost


def caption_cues(words, max_words=8):
    """Sentence-aware subtitle chunks with the cheapest break points."""
    sentences, current = [], []
    for w in words:
        current.append(w)
        if re.search(r'[.!?…]["”’)]?$', w['text']):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    cues = []
    for sentence in sentences:
        n = len(sentence)
        best = [0.0] + [math.inf] * n
        back = [0] * (n + 1)
        for i in range(1, n + 1):
            for j in range(max(0, i - max_words), i):
                cost = best[j] + chunk_cost(sentence[j:i], sentence[i] if i < n else None, n)
                if cost < best[i]:
                    best[i], back[i] = cost, j
        cuts, i = [], n
        while i > 0:
            cuts.append((back[i], i))
            i = back[i]
        for j, i in reversed(cuts):
            group = sentence[j:i]
            cues.append(dict(start=group[0]['start'], end=group[-1]['end'],
                             text=' '.join(w['text'] for w in group)))
    for a, b in zip(cues, cues[1:]):
        a['end'] = min(max(a['end'] + 0.15, a['start'] + 0.9), b['start'] - 0.03)
    if cues:
        cues[-1]['end'] = max(cues[-1]['end'] + 0.3, cues[-1]['start'] + 0.9)
    return cues


def srt_time(t):
    ms = round(t * 1000)
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def apply_lexicon(text, lexicon):
    """Kokoro reads [word](/phonemes/) with the given pronunciation; subtitles keep the plain word."""
    for word, phonemes in lexicon.items():
        text = re.sub(rf'(?<![\[\w]){re.escape(word)}(?![\w\]])', f'[{word}](/{phonemes}/)', text)
    return text


def voice_cache_key(spoken, voice, speed, language='b'):
    # Preserve existing British-English checkpoints; other languages need their
    # own identity even when text, speaker and speed happen to match.
    return digest([spoken, voice, speed] + ([] if language == 'b' else [language]))


def cached_voice(wav, meta, key):
    try:
        entry = json.loads(meta.read_text())
        if entry.get('key') != key:
            return None
        audio, rate = sf.read(wav, dtype='float32')
        if rate != RATE or audio.ndim != 1 or len(audio) == 0:
            return None
        words = entry['words']
        if not isinstance(words, list):
            return None
        return audio, words
    except (OSError, ValueError, RuntimeError, KeyError):
        return None


def write_audio_atomic(path, audio, rate):
    path = Path(path)
    part = path.with_name(path.stem + '.part' + path.suffix)
    try:
        sf.write(part, audio, rate)
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def file_content_digest(path):
    sha = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            sha.update(chunk)
    return sha.hexdigest()


def step_voice(script, root):
    import inference
    try:
        with inference.local_slot():
            return _step_voice(script, root)
    finally:
        inference.release_unused_memory()


def _step_voice(script, root):
    from compliance.runtime import record_software_environment
    record_software_environment()
    from compliance.registry import check_model
    from compliance.provenance import runtime_use,voice_cache_receipt,cached_voice_revisions
    check_model('kokoro')
    pipeline = None  # cached narration must not load a multi-GB model
    voice, speed = script.get('voice', 'bm_george'), script.get('speed', 0.95)
    beat_dir = root / 'beats'
    beat_dir.mkdir(exist_ok=True)
    timeline, t, words_all = [], LEAD, []
    clips = []
    for i, beat in enumerate(beats_of(script)):
        card_start = None
        if beat['first_in_chapter'] and has_card(script, beat['chapter']):
            card_start, t = t, t + CARD_LEAD
        spoken = apply_lexicon(beat['text'], script.get('lexicon', {}))
        key = voice_cache_key(spoken, voice, speed, script.get('lang', 'b'))
        wav, meta = beat_dir / f'beat_{i:04d}.wav', beat_dir / f'beat_{i:04d}.json'
        cached = cached_voice(wav, meta, key)
        if cached is not None:
            model_rev,voice_rev=cached_voice_revisions(meta,wav,voice)
            runtime_use('model','kokoro',provider_id='kokoro-82m',revision=model_rev)
            runtime_use('voice',voice,provider_id='kokoro-voice-bm_george' if voice=='bm_george' else 'kokoro-voice-unspecified',revision=voice_rev)
            financial.cache_hit('kokoro','narration',{'narration_characters':len(spoken),'narration_requests':1})
            audio, words = cached
        else:
            if pipeline is None:
                check_model('kokoro-voice-bm_george' if voice=='bm_george' else 'kokoro-voice-unspecified')
                from kokoro import KPipeline
                pipeline = KPipeline(lang_code=script.get('lang', 'b'),
                                     device=settings.resolve_device(settings.get().tts_device))
            audio, words = synthesize(pipeline, spoken, voice, speed)
            words = fill_times(words)
            write_audio_atomic(wav, audio, RATE)
            save_json(meta, dict(key=key, words=words,compliance_provenance=voice_cache_receipt(wav,voice)))
            print(f'voiced beat {i + 1}: {len(audio) / RATE:.1f}s', flush=True)
        seconds = len(audio) / RATE
        pause = beat.get('pause', CHAPTER_PAUSE if beat['last_in_chapter'] else BEAT_PAUSE)
        timeline.append(dict(index=i, chapter=beat['chapter'], start=round(t, 4), speech_end=round(t + seconds, 4),
                             text=beat['text'], **({'card_start': round(card_start, 4)} if card_start is not None else {})))
        words_all += [dict(w, start=w['start'] + t, end=w['end'] + t) for w in display_words(words)]
        clips.append((t, audio))
        t += seconds + pause
    total = t + TAIL
    for a, b in zip(timeline, timeline[1:]):
        a['end'] = b.get('card_start', b['start'])
    timeline[-1]['end'] = round(total, 4)
    narration = np.zeros(int(math.ceil(total * RATE)), dtype=np.float32)
    for start, audio in clips:
        s = int(round(start * RATE))
        narration[s:s + len(audio)] += audio
    tempo = 1.0
    target = script.get('target_duration_seconds')
    if target is not None:
        tempo = total / target
        if not 0.75 <= tempo <= 1.35:
            raise ProductionError('Target duration requires an unnatural narration pace; edit the script instead. Cached voice work is preserved.')
        native = root / 'narration.native.part.wav'
        adjusted = root / 'narration.tempo.part.wav'
        try:
            write_audio_atomic(native, narration, RATE)
            ffmpeg('-i', native, '-vn', '-af', f'atempo={tempo:.12f},apad,atrim=duration={target:.8f}',
                   '-ar', str(RATE), '-c:a', 'pcm_s16le', adjusted, media=total, what='adjusting narration pace')
            info = sf.info(adjusted)
            if info.channels != 1 or abs(info.duration - target) > 0.02:
                raise ProductionError('Narration pace adjustment returned an invalid duration or channel layout')
            adjusted.replace(root / 'narration.wav')
        finally:
            native.unlink(missing_ok=True)
            adjusted.unlink(missing_ok=True)
        for beat in timeline:
            for field in ('start', 'speech_end', 'end', 'card_start'):
                if field in beat: beat[field] = round(beat[field] / tempo, 6)
            beat['source_tempo'] = tempo
        words_all = [dict(w, start=w['start'] / tempo, end=w['end'] / tempo) for w in words_all]
        total = target
    else:
        write_audio_atomic(root / 'narration.wav', narration, RATE)
    cues = caption_cues(words_all)
    (root / 'captions.srt').write_text(''.join(
        f"{n}\n{srt_time(c['start'])} --> {srt_time(c['end'])}\n{c['text']}\n\n" for n, c in enumerate(cues, 1)))
    save_json(root / 'timeline.json', dict(total=round(total, 4), beats=timeline, source_tempo=tempo))
    print(f'Narration {total / 60:.1f} min, {len(timeline)} beats, {len(cues)} captions')


# ---------------------------------------------------------------- score

def has_card(script, chapter):
    return script['chapters'][chapter].get('card', chapter > 0)


def chapter_starts(timeline):
    """Where each chapter begins on screen (its title card, if it has one)."""
    starts = {}
    for beat in timeline['beats']:
        starts.setdefault(beat['chapter'], 0.0 if not starts else beat.get('card_start', beat['start']))
    return [starts[c] for c in sorted(starts)]


def step_score(script, root):
    import score
    from production.music import enabled
    if not enabled(script):return None
    timeline = json.loads((root / 'timeline.json').read_text())
    starts = chapter_starts(timeline)
    hits = [round(s['start'] + 0.25, 3) for s in shots_of(script, timeline, root)
            if (s['visual'].get('graphic') or {}).get('type') in ('date', 'counter', 'title') and s['start'] not in starts]
    try:return score.render(script,starts,timeline['total'],root,hits)
    except ValueError as exc:raise ProductionError(f'Invalid background music plan: {exc}') from None


# ---------------------------------------------------------------- shots

MIN_CUT = 1.5          # shortest shot a cut may create, seconds


def beat_words(tl, root):
    """Source cache stays immutable; consumers use the narration's presentation pace."""
    words = json.loads((root / 'beats' / f"beat_{tl['index']:04d}.json").read_text())['words']
    tempo = tl.get('source_tempo', 1.0)
    return display_words([dict(w, start=w['start'] / tempo, end=w['end'] / tempo) for w in words])


def cut_points(beat, tl, root, cuts):
    """Times (absolute) where a beat's "cuts" start, each just before its cue word ("at") is spoken (the
    first occurrence after the previous cut), plus the narration each resulting shot covers."""
    words = beat_words(tl, root)
    spoken = [norm_word(w['text']) for w in words]
    times, splits, i = [], [0], 0
    for cut in cuts:
        cue = norm_word(cut['at'])
        try:
            i = spoken.index(cue, i)
        except ValueError:
            raise ValueError(f"beat {tl['index'] + 1}: cut word {cut['at']!r} is not spoken (in order)") from None
        times.append(round(tl['start'] + words[i]['start'] - 0.12, 3))
        splits.append(i)
        i += 1
    splits.append(len(words))
    texts = [' '.join(w['text'] for w in words[a:b]) for a, b in zip(splits, splits[1:])]
    return times, texts


def shots_of(script, timeline, root=None):
    """Group beats into shots. A beat with "hold": true extends the previous shot; a visual's "cuts"
    ([{"at": "word", <visual>}, ...]) split its beat into more shots, each starting on its spoken cue word,
    so a long line can change picture without touching the narration. Cuts need root (word timings)."""
    shots = []
    for beat, tl in zip(beats_of(script), timeline['beats']):
        if beat.get('hold') and shots and not beat['first_in_chapter']:
            shots[-1]['end'] = tl['end']
            shots[-1]['beats'].append(tl['index'])
            shots[-1]['text'] += ' ' + beat['text']
            continue
        visual = beat.get('visual', {})
        start = 0.0 if not shots else tl['start']
        cuts = visual.get('cuts') or []
        if not cuts:
            shots.append(dict(index=len(shots), chapter=beat['chapter'], start=start, end=tl['end'],
                              beats=[tl['index']], text=beat['text'], visual=visual, part=0))
            continue
        if root is None:
            raise ValueError('shots_of needs root to place cuts on their spoken words')
        times, texts = cut_points(beat, tl, root, cuts)
        bounds = [start, *times, tl['end']]
        parts = [{k: v for k, v in visual.items() if k != 'cuts'}] + [{k: v for k, v in c.items() if k != 'at'} for c in cuts]
        for k, part in enumerate(parts):
            if bounds[k + 1] - bounds[k] < MIN_CUT:
                raise ValueError(f"beat {tl['index'] + 1}: a cut leaves a {bounds[k + 1] - bounds[k]:.1f} s shot "
                                 f"(minimum {MIN_CUT} s); move the cut word")
            shots.append(dict(index=len(shots), chapter=beat['chapter'], start=bounds[k], end=bounds[k + 1],
                              beats=[tl['index']], text=texts[k], visual=part, part=k))
    return shots


def shot_label(shot):
    """A clip name that survives shots being added or removed elsewhere: its first beat, plus a letter for
    the parts of a cut beat (b0022, b0022b, ...)."""
    part = shot.get('part', 0)
    return f"b{shot['beats'][0]:04d}" + ('' if not part else 'abcdefghij'[part])


# ---------------------------------------------------------------- visuals

def commons_asset(title, retriever):
    response = retriever.session.get(retriever.API_URL, params={
        'action': 'query', 'format': 'json', 'formatversion': 2, 'titles': title,
        'prop': 'imageinfo', 'iiprop': 'url|size|mime|extmetadata', 'iiurlwidth': 3840}, timeout=30)
    response.raise_for_status()
    pages = response.json().get('query', {}).get('pages', [])
    info = next((p['imageinfo'][0] for p in pages if p.get('imageinfo')), None)
    if not info or info.get('mime') not in {'image/jpeg', 'image/png', 'image/tiff', 'image/webp'}:
        raise ValueError(f'not an available image: {title}')
    meta = info.get('extmetadata', {})
    license_name = retriever.clean_text(retriever.get_metadata(meta, 'LicenseShortName'))
    if not (retriever.allowed_license(license_name) or license_name.lower() in {'pdm', 'public domain mark'}):
        raise ValueError(f'license not allowed ({license_name}): {title}')
    artist = retriever.clean_text(retriever.get_metadata(meta, 'Artist')) or 'Unknown'
    pageid = next((p.get('pageid') for p in pages if p.get('imageinfo')), None)
    return dict(id='commons-' + digest(title), provider='Wikimedia', kind='image', title=title,
                url=info.get('thumburl') or info['url'], source=info['descriptionurl'], artist=artist[:120],
                license=license_name, license_url=retriever.get_metadata(meta, 'LicenseUrl'),
                width=info['width'], height=info['height'], pageid=pageid,
                rights_metadata={k:meta[k].get('value') for k in ('Artist','Credit','Copyrighted','Restrictions','UsageTerms','LicenseShortName','LicenseUrl','AttributionRequired') if isinstance(meta.get(k),dict)},
                credit=retriever.clean_text(retriever.get_metadata(meta,'Credit')))


def materialize_small(candidate, folder, session, cv):
    """Small archival photos are allowed for the framed "print" style, which never stretches them far."""
    ident = hashlib.sha256(candidate['url'].encode()).hexdigest()[:24]
    raw, poster = folder / f'{ident}.raw', folder / f'{ident}.jpg'
    cv.download(candidate['url'], raw, session)
    if not poster.exists():
        with Image.open(raw) as im:
            im = ImageOps.exif_transpose(im).convert('RGB')
            if im.width < 300 or im.height < 200:
                raise ValueError('image too small even for a print')
            im.save(poster, quality=95)
    from compliance.provenance import attach
    attach(candidate,poster,source_path=raw,changes=['EXIF orientation applied','converted to RGB JPEG'])
    return poster


def fetch(candidate, folder, session, cv, attempts=4, small_ok=False):
    """Download with retries: flaky CDNs should not push a curated shot into automatic search."""
    import time
    if financial.active():
        attempts = min(attempts, financial.ledger().policy['max_retries'] + 1)
    for attempt in range(attempts):
        if attempt and financial.active():
            with financial.operation('external-media','retrieval_retry',{'retries':1},attempt=attempt):
                pass
        try:
            if small_ok and candidate['kind'] == 'image':
                return materialize_small(candidate, folder, session, cv)
            return cv.materialize(candidate, folder, session)[0]
        except (OSError, ConnectionError) as exc:      # requests' network errors are OSErrors
            if attempt == attempts - 1:
                raise
            wait = 3 * 2 ** attempt
            print(f'  retry in {wait}s ({type(exc).__name__})', flush=True)
            time.sleep(wait)


def crop_still(path, crop):
    """Cut a region out of a downloaded photo, e.g. one face from a group portrait.

    crop is [left, top, right, bottom] as fractions of the image. The cut is taken from the
    full-resolution download when it is still on disk, so a tight crop stays as sharp as possible."""
    left, top, right, bottom = (float(v) for v in crop)
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError(f'crop must be fractions [left, top, right, bottom]: {crop}')
    path = Path(path)
    out = path.with_name(f'{path.stem}_crop{digest(crop)[:8]}.jpg')
    if out.exists():
        return out
    source = path.with_suffix('.raw') if path.with_suffix('.raw').exists() else path
    with Image.open(source) as im:
        im = ImageOps.exif_transpose(im).convert('RGB')
        box = (round(left * im.width), round(top * im.height), round(right * im.width), round(bottom * im.height))
        part = im.crop(box)
    if part.width < 500 or part.height < 400:
        raise ValueError(f'crop too small ({part.width}x{part.height})')
    part.thumbnail((2560, 2560))
    part.save(out, quality=95)
    return out


def pixabay_asset(ref, key, cache, cv):
    from compliance.registry import check_retrieval
    check_retrieval('Pixabay')
    """An exact Pixabay item, "video:<id>" (full-HD clip) or "image:<id>"."""
    kind, _, ident = ref.partition(':')
    video = kind == 'video'
    url = 'https://pixabay.com/api/videos/' if video else 'https://pixabay.com/api/'
    hits = cv.get_json(url, {'key': key, 'id': ident}, cache).get('hits', [])
    if not hits:
        raise ValueError(f'Pixabay item not found: {ref}')
    hit = hits[0]
    if video:
        variants = [v for v in hit['videos'].values() if v.get('url') and (v.get('width', 0) >= 1280 or
                    v.get('height', 0) >= 1920)]           # full-HD vertical clips are centre-cropped
        if not variants:
            raise ValueError(f'no HD rendition: {ref}')
        best = min(variants, key=lambda v: abs(v['width'] - 1920))
        media, width, height = best['url'], best['width'], best['height']
    else:
        media, width, height = hit['largeImageURL'], hit['imageWidth'], hit['imageHeight']
    return dict(id=f'pixabay-{video}-{ident}', provider='Pixabay', kind='video' if video else 'image',
                title=hit.get('tags', ''), url=media, source=hit.get('pageURL'), artist=hit.get('user'),
                license='Pixabay Content License', license_url='https://pixabay.com/service/license-summary/',
                width=width, height=height, duration=hit.get('duration'))


def graphic_asset(graphic, shot, work, retriever, cv):
    """An original animated graphic; its poster frame stands in for it on review sheets."""
    asset = dict(provider='Graphic', kind='graphic', title=f"{graphic['type']} graphic", source='', artist='Gilded Echo',
                 license='original', license_url='', graphic=graphic, backdrop=None)
    if graphic.get('backdrop'):
        back = commons_asset(graphic['backdrop'], retriever)
        path, _ = cv.materialize(back, work / 'assets', retriever.session)
        if graphic.get('crop'):
            path = crop_still(path, graphic['crop'])
            asset['crop'] = graphic['crop']
            from compliance.provenance import attach
            attach(back,path,changes=['cropped to selected region'])
        asset.update({k: back[k] for k in ('title', 'source', 'artist', 'license', 'license_url')},
                     pageid=back.get('pageid'), backdrop=str(path))
        asset['provenance']={'components':[back['provenance']]}
        if graphic['type'] == 'portrait':                     # the portrait card shows the photo itself, sharp
            graphic = dict(graphic, photo=str(path))
            asset['graphic'] = graphic
    elif graphic['type'] == 'portrait':
        raise ValueError('a portrait graphic needs a "backdrop" photo')
    asset['id'] = 'graphic-' + digest([graphic, graphics.VERSION, shot['index']])
    folder = work / 'graphics'
    folder.mkdir(exist_ok=True)
    poster = folder / f"{asset['id']}.jpg"
    graphics.still(graphic, shot['end'] - shot['start'], poster, asset['backdrop'])
    return dict(asset, local_path=str(poster), selection_type='graphic')


def backfill_pageids(picks, session, api_url):
    """Picks chosen before page ids were recorded get them now (they make the short credit links): one
    Commons API request per 50 files. Returns how many picks gained an id."""
    missing = {}
    for pick in picks.values():
        source = pick.get('source') or ''
        if '://commons.wikimedia.org/wiki/' in source and not pick.get('pageid'):
            title = urllib.parse.unquote(source.split('/wiki/', 1)[1]).replace('_', ' ')
            missing.setdefault(title, []).append(pick)
    titles, found = list(missing), 0
    for i in range(0, len(titles), 50):
        response = session.get(api_url, params={'action': 'query', 'format': 'json', 'formatversion': 2,
                                                'titles': '|'.join(titles[i:i + 50])}, timeout=30)
        response.raise_for_status()
        query = response.json().get('query', {})
        asked = {n['to']: n['from'] for n in query.get('normalized', [])}
        for page in query.get('pages', []):
            for pick in missing.get(asked.get(page.get('title'), page.get('title')), []):
                if page.get('pageid'):
                    pick['pageid'] = page['pageid']
                    found += 1
    return found


class DeferredRetriever:
    """Original graphics/cached picks do not initialize external media services."""
    def __init__(self,factory):self.factory=factory;self.loaded=None
    def __getattr__(self,name):
        if self.loaded is None:self.loaded=self.factory()
        return getattr(self.loaded,name)
    def release(self):return self.loaded.evaluator.release() if self.loaded else False
    def stats(self):
        evaluator=self.loaded.evaluator if self.loaded else None
        return dict(evaluator.stats,vision_model=evaluator.model) if evaluator else dict(model_calls=0,model_seconds=0,cache_hits=0,duplicate_hits=0,basic_rejections=0,vision_model=None)


def step_visuals(script, root, contact, only):
    import cinematic_v2 as cv
    from src.image_retriever import HistoricalImageRetriever
    if script.get('topic_terms'):
        cv.TOPIC_TERMS = script['topic_terms']
    cv.TOPIC_VARIANTS = script.get('topic_variants', [])      # the built-in table is for Roman history
    timeline = json.loads((root / 'timeline.json').read_text())
    shots = shots_of(script, timeline, root)
    work = root / 'visuals'
    for name in ('assets', 'api_cache'):
        (work / name).mkdir(parents=True, exist_ok=True)
    retriever = DeferredRetriever(lambda:HistoricalImageRetriever(cache_dir=work / 'assets', contact=contact))
    try:
        key = cv.key_from_env()
        picks_path = work / 'picks.json'
        picks = json.loads(picks_path.read_text()) if picks_path.exists() else {}
        used = set()
        for shot in shots:
            spec = digest([shot['visual'], shot['text']])
            old = picks.get(str(shot['index']))
            if old and old.get('spec') == spec and shot['index'] not in only and Path(old.get('local_path') or '').is_file():
                used.add(old['id'])
                continue
            visual = shot['visual']
            print(f"SHOT {shot['index'] + 1}/{len(shots)}: {shot['text'][:70]}", flush=True)
            asset = None
            if visual.get('graphic'):
                try:
                    asset = graphic_asset(visual['graphic'], shot, work, retriever, cv)
                    print(f"  graphic: {visual['graphic']['type']}", flush=True)
                except (financial.FinancialStop,ComplianceStop):
                    raise
                except Exception as exc:
                    print(f'  UNRESOLVED graphic: {type(exc).__name__}: {exc}', flush=True)
                    picks.pop(str(shot['index']), None)
                    save_json(picks_path, picks)
                    continue
            for ref in [] if asset else visual.get('pixabay', []):
                try:
                    candidate = pixabay_asset(ref, key, work / 'api_cache', cv)
                    if candidate['id'] in used and not visual.get('reuse'):   # "reuse": a deliberate callback
                        continue
                    path = fetch(candidate, work / 'assets', retriever.session, cv)
                    asset = dict(candidate, local_path=str(path), selection_type='curated')
                    print(f'  curated: pixabay {ref}', flush=True)
                    break
                except (financial.FinancialStop,ComplianceStop):
                    raise
                except Exception as exc:
                    print(f'  skip pixabay {ref}: {type(exc).__name__}: {exc}', flush=True)
            for title in [] if asset else visual.get('commons', []):
                try:
                    candidate = commons_asset(title, retriever)
                    crop = visual.get('crop')
                    if crop:                                   # a different region of a photo is a different shot
                        candidate = dict(candidate, id=f"{candidate['id']}#crop{digest(crop)[:8]}", crop=crop)
                    if candidate['id'] in used and not visual.get('reuse'):
                        continue
                    path = fetch(candidate, work / 'assets', retriever.session, cv, small_ok=visual.get('motion') == 'print')
                    if crop:
                        path = crop_still(path, crop)
                    asset = dict(candidate, local_path=str(path), selection_type='curated')
                    print(f'  curated: {title}', flush=True)
                    break
                except (financial.FinancialStop,ComplianceStop):
                    raise
                except Exception as exc:  # report and fall through to the next option
                    print(f'  skip {title}: {type(exc).__name__}: {exc}', flush=True)
            if asset is None and (visual.get('commons') or visual.get('pixabay')) and not visual.get('query'):
                print('  UNRESOLVED: no curated option could be fetched (add "query" to allow search)', flush=True)
                picks.pop(str(shot['index']), None)
                save_json(picks_path, picks)
                continue
            if asset is None:
                query = visual.get('query') or shot['text']
                context = shot['text'] + (' Visual: ' + visual['description'] if visual.get('description') else '')
                pick_shot = dict(index=shot['index'], query=query, narration=context,
                                 frames=int((shot['end'] - shot['start']) * FPS), human=bool(visual.get('people')))
                try:
                    asset = cv.pick(pick_shot, key, work / 'api_cache', work / 'assets', retriever, used, False)
                except (financial.FinancialStop,ComplianceStop):
                    raise
                except RuntimeError as exc:
                    print(f'  UNRESOLVED: {exc}', flush=True)
                    picks.pop(str(shot['index']), None)
                    save_json(picks_path, picks)
                    continue
            used.add(asset['id'])
            from compliance.provenance import attach
            provenance=attach(asset,Path(asset['local_path']),changes=['cropped to selected region'] if asset.get('crop') else [])
            provenance['production_usage']={'shot':shot['index']+1,'start':shot['start'],'end':shot['end'],'beats':shot.get('beats',[])}
            picks[str(shot['index'])] = dict(asset, spec=spec)
            save_json(picks_path, picks)
        try:                                   # credits still work without ids (full page URLs), so never fatal
            if any('commons.wikimedia.org/wiki/' in (p.get('source') or '') and not p.get('pageid') for p in picks.values()) and backfill_pageids(picks, retriever.session, retriever.API_URL):
                save_json(picks_path, picks)
        except financial.FinancialStop:
            raise
        except Exception as exc:
            print(f'  page ids for credit links not fetched ({type(exc).__name__}); credits will use full URLs')
        missing = [s['index'] + 1 for s in shots if str(s['index']) not in picks]
        print(f'Visuals: {len(shots) - len(missing)}/{len(shots)} shots chosen' +
              (f'; unresolved shots: {missing}' if missing else ''))
    finally:
        unloaded = retriever.release()
    stats = retriever.stats()
    print(f"Vision checks: {stats['model_calls']} model calls ({stats['model_seconds']:.0f} s), {stats['cache_hits']} "
          f"cached, {stats['duplicate_hits']} near-duplicates reused, {stats['basic_rejections']} rejected without the "
          f"model{'; model unloaded' if unloaded else ''}", flush=True)
    if missing:raise ProductionError(f'Visual acquisition stopped with unresolved shots {missing}; selected assets are checkpointed. No placeholder export was generated.')
    return dict(vision=stats)


# ---------------------------------------------------------------- review

def step_review(script, root):
    timeline = json.loads((root / 'timeline.json').read_text())
    shots = shots_of(script, timeline, root)
    picks = json.loads((root / 'visuals/picks.json').read_text())
    out = root / 'review'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    font = ImageFont.truetype(settings.font_file('ui')[0], 15, index=settings.font_file('ui')[1])
    bold = ImageFont.truetype(settings.font_file('ui_bold')[0], 16, index=settings.font_file('ui_bold')[1])
    tw, th, cols, rows = 400, 225, 4, 4
    cell_h = th + 70
    for page in range(math.ceil(len(shots) / (cols * rows))):
        sheet = Image.new('RGB', (cols * tw, rows * cell_h), 'white')
        draw = ImageDraw.Draw(sheet)
        for n, shot in enumerate(shots[page * cols * rows:(page + 1) * cols * rows]):
            x, y = n % cols * tw, n // cols * cell_h
            pick = picks.get(str(shot['index']))
            if pick:
                poster = Path(pick['local_path'])
                poster = poster if poster.suffix != '.mp4' else poster.with_suffix('.jpg')
                with Image.open(poster) as im:
                    sheet.paste(ImageOps.fit(im.convert('RGB'), (tw - 6, th - 6)), (x + 3, y + 3))
            else:
                draw.rectangle([x + 3, y + 3, x + tw - 3, y + th - 3], fill='#c0392b')
            m, s = divmod(int(shot['start']), 60)
            draw.text((x + 6, y + th + 2), f"#{shot['index'] + 1}  {m}:{s:02d}  {(pick or {}).get('provider', 'MISSING')}",
                      font=bold, fill='black')
            words, line, lines = shot['text'].split(), '', []
            for word in words:
                if draw.textlength(line + ' ' + word, font=font) > tw - 12:
                    lines.append(line)
                    line = word
                else:
                    line = (line + ' ' + word).strip()
            lines.append(line)
            for k, text in enumerate(lines[:3]):
                draw.text((x + 6, y + th + 22 + k * 16), text + (' …' if k == 2 and len(lines) > 3 else ''),
                          font=font, fill='#333')
        sheet.save(out / f'review_{page + 1:02d}.jpg', quality=82)
    print(f'Review sheets: {out}')


# ---------------------------------------------------------------- render

def ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * t)


def motion_rects(iw, ih, motion, frames):
    """Source rectangles (x0, y0, x1, y1) for each frame of a camera move."""
    scale = max(W / iw, H / ih)
    cw, ch = W / scale, H / scale                     # full-cover crop size in source pixels
    cx, cy = iw / 2, ih / 2
    rects = []
    for f in range(frames):
        t = ease(f / max(frames - 1, 1))
        if motion in ('zoom_in', 'zoom_out'):
            z = 1 + 0.12 * (t if motion == 'zoom_in' else 1 - t)
            w, h = cw / z, ch / z
            x, y = cx - w / 2, (ih - h) * 0.4         # sit a little above centre (faces)
        elif motion in ('pan_left', 'pan_right'):
            w, h = cw / 1.1, ch / 1.1
            travel = min(iw - w, w * 0.25)
            x0 = (iw - w - travel) / 2
            x = x0 + travel * (t if motion == 'pan_right' else 1 - t)
            y = (ih - h) * 0.4
        else:                                         # tilt_down / tilt_up
            w, h = cw / 1.05, ch / 1.05
            travel = min(ih - h, h * 0.6)
            y0 = max(0, (ih - h - travel) * 0.25)
            y = y0 + travel * (t if motion == 'tilt_down' else 1 - t)
            x = (iw - w) / 2
        x, y = min(max(x, 0), iw - w), min(max(y, 0), ih - h)
        rects.append((x, y, x + w, y + h))
    return rects


def frame_writer(out, seconds, encoder=None, filter_args=()):
    """An ffmpeg process that encodes raw RGB frames from stdin (the intermediate encoder; libx264 CRF 17 by default,
    as before the encoder work)."""
    encoder = encoder or encoding.LEGACY_INTERMEDIATE
    return lifecycle.start([settings.get().ffmpeg, '-v', 'error', '-y', *filter_args, '-f', 'rawvideo', '-pix_fmt',
                            'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-', '-frames:v', str(round(seconds * FPS)),
                            *encoder.args(), str(out)], stdin=subprocess.PIPE)


def close_writer(proc, out, seconds, encoder, started):
    if lifecycle.finish(proc, settings.ffmpeg_timeout(seconds), f'encoding {Path(out).name}'):
        raise RuntimeError(f'ffmpeg failed rendering {out}')
    encoding.log_encode('shot', encoder or encoding.LEGACY_INTERMEDIATE, seconds, started)


def render_image(src, out, seconds, motion, opts=None):
    opts = opts or {}
    frames = round(seconds * FPS)
    with Image.open(src) as raw:
        image = ImageOps.exif_transpose(raw).convert('RGB')
    if motion == 'print':
        # a small archival photo shown as a framed print, never stretched far beyond its real size
        background = ImageOps.fit(image, (W, H)).filter(ImageFilter.GaussianBlur(28))
        background = Image.eval(background, lambda v: int(v * 0.32))
        scale = min(2.0, H * 0.7 / image.height, W * 0.62 / image.width)
        fg = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
        border = 14
        framed = ImageOps.expand(fg, border=border, fill=(238, 233, 222))
        shadow = Image.new('L', (W, H), 0)
        x, y = (W - framed.width) // 2, int(H * 0.46 - framed.height / 2)
        ImageDraw.Draw(shadow).rectangle([x + 14, y + 20, x + framed.width + 14, y + framed.height + 20], fill=190)
        canvas = background.copy()
        canvas.paste((0, 0, 0), mask=shadow.filter(ImageFilter.GaussianBlur(22)))
        canvas.paste(framed, (x, y))
        image, motion = canvas.resize((int(W * 1.1), int(H * 1.1)), Image.Resampling.LANCZOS), 'zoom_in_soft'
    elif motion == 'fit' or (motion is None and image.width / image.height < 1.05):
        # whole picture visible over a blurred, darkened copy; gentle push-in
        background = ImageOps.fit(image, (W, H)).filter(ImageFilter.GaussianBlur(30))
        background = Image.eval(background, lambda v: int(v * 0.45))
        fh = int(H * 0.94)
        fg = image.resize((int(image.width * fh / image.height), fh), Image.Resampling.LANCZOS)
        if fg.width > W * 0.94:
            fw = int(W * 0.94)
            fg = image.resize((fw, int(image.height * fw / image.width)), Image.Resampling.LANCZOS)
        canvas = background.copy()
        canvas.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
        image, motion = canvas.resize((int(W * 1.1), int(H * 1.1)), Image.Resampling.LANCZOS), 'zoom_in_soft'
    # keep the source only as large as the move needs, for speed
    if image.width > W * 2.2:
        factor = W * 2.2 / image.width
        image = image.resize((int(image.width * factor), int(image.height * factor)), Image.Resampling.LANCZOS)
    if motion == 'zoom_in_soft':
        cw, ch = image.size
        rects = []
        for f in range(frames):
            z = 1 + 0.05 * ease(f / max(frames - 1, 1))
            rects.append(((cw - cw / z) / 2, (ch - ch / z) / 2, (cw + cw / z) / 2, (ch + ch / z) / 2))
    else:
        rects = motion_rects(image.width, image.height, motion, frames)
    started = time.time()
    proc = frame_writer(out, seconds, opts.get('encoder'), opts.get('filter_args', ()))
    encoding.feed(proc, lambda n: image.transform((W, H), Image.Transform.EXTENT, rects[n],
                                                  Image.Resampling.BICUBIC).tobytes(),
                  len(rects), opts.get('frame_threads', 1))
    close_writer(proc, out, seconds, opts.get('encoder'), started)


def render_video(src, out, seconds, opts=None):
    opts = opts or {}
    encoder = opts.get('encoder') or encoding.LEGACY_INTERMEDIATE
    started = time.time()
    ffmpeg(*opts.get('filter_args', ()), *opts.get('decode', ()), '-stream_loop', -1, '-i', src, '-t', f'{seconds:.3f}',
           '-vf', f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1,format=yuv420p',
           '-an', *encoder.args(), out, media=seconds, what=f'encoding {Path(out).name}')
    encoding.log_encode('shot', encoder, seconds, started)


def render_shot(job):
    src, out, seconds, extra, kind, *rest = job   # extra: camera move, or a graphic's backdrop
    options = [rest[0]] if rest and rest[0] else []   # encoder, drawing threads, decode and filter settings
    out = Path(out)
    part = out.with_name(out.stem + '.part.mp4')  # an interrupted render must never look finished
    if kind == 'video':
        render_video(src, part, seconds, *options)
    elif kind == 'graphic':
        graphics.render(src, part, seconds, extra, *options)
    else:
        render_image(src, part, seconds, extra, *options)
    part.replace(out)
    return out


def roman(n):
    out = ''
    for value, numeral in ((10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')):
        while n >= value:
            out, n = out + numeral, n - value
    return out


def music_bed(tracks, seconds, out):
    """Sequence (and loop) the music tracks with 4 s crossfades to cover the video."""
    if not tracks:
        return None
    decoded = []
    for track in tracks:
        raw = lifecycle.run([settings.get().ffmpeg, '-v', 'error', '-i', str(track), '-f', 'f32le',
                             '-ac', '2', '-ar', '48000', '-'], timeout=settings.ffmpeg_timeout(seconds),
                            what='decoding music', capture=True).stdout
        decoded.append(np.frombuffer(raw, dtype=np.float32).reshape(-1, 2))
    need, fade = int(seconds * 48000), int(4 * 48000)
    if any(len(track) == 0 for track in decoded):
        raise ProductionError('music track contains no audio samples')
    # Allocate the output once; repeated concatenation copied the whole growing
    # documentary soundtrack on every loop and doubled peak memory temporarily.
    bed = np.empty((need, 2), dtype=np.float32)
    filled = min(need, len(decoded[0]))
    bed[:filled] = decoded[0][:filled]
    k = 1
    while filled < need:
        nxt = decoded[k % len(decoded)]
        overlap = min(fade, filled, len(nxt) // 2)
        if overlap:
            ramp = np.linspace(0, 1, overlap)[:, None]
            bed[filled - overlap:filled] = bed[filled - overlap:filled] * (1 - ramp) + nxt[:overlap] * ramp
        count = min(len(nxt) - overlap, need - filled)
        bed[filled:filled + count] = nxt[overlap:overlap + count]
        filled += count
        k += 1
    sf.write(out, bed, 48000)
    return out


def norm_word(text):
    return re.sub(r'[^\w]', '', text.lower())


def shot_words(shot, timeline, root):
    """Spoken words of a shot, timed from the start of the shot (only those inside it: a cut shares its
    beat with the shots around it)."""
    words, length = [], shot['end'] - shot['start']
    for index in shot['beats']:
        tl = timeline['beats'][index]
        offset = tl['start'] - shot['start']
        words += [dict(w, start=w['start'] + offset, end=w['end'] + offset) for w in beat_words(tl, root)]
    return [w for w in words if w['start'] >= -0.2 and w['start'] < length]


def synced(graphic, words, label=''):
    """Resolve a graphic's "sync" cue words (and a spoken quote) to times within its shot."""
    spec = {k: v for k, v in graphic.items() if k != 'backdrop'}
    spoken = [norm_word(w['text']) for w in words]
    if graphic.get('sync'):
        times, i = [], 0
        for cue in graphic['sync']:
            key = norm_word(cue)
            j = next((j for j in range(i, len(spoken)) if spoken[j].startswith(key)), None)
            if j is None:
                raise ProductionError(f'{label}: sync word {cue!r} is not spoken in this shot')
            times.append(round(words[j]['start'], 3))
            i = j + 1
        spec['times'] = times
    if graphic['type'] == 'quote':
        raw = graphic['text'].split()
        target = [norm_word(w) for w in raw if norm_word(w)]
        for s in range(len(spoken) - len(target) + 1):
            if spoken[s:s + len(target)] == target:
                times, k = [], 0                         # one time per displayed word ("…" takes the next)
                for w in raw:
                    times.append(round(words[s + min(k, len(target) - 1)]['start'], 3))
                    k += bool(norm_word(w))
                spec['word_times'] = times
                break
    return spec


def render_cache_digest(parts):
    if os.environ.get('GILDED_ECHO_PORTABLE_CACHE') != '1':
        return digest(parts)
    def portable(value):
        if isinstance(value,dict):
            return {k:portable(v) for k,v in value.items()}
        if isinstance(value,list):
            return [portable(v) for v in value]
        if isinstance(value,str) and Path(value).is_absolute() and Path(value).is_file():
            return {'asset_sha256':file_content_digest(value)}
        return value
    import platform
    # Font defaults differ across operating systems. Explicit font sets and encoder
    # settings must not silently share incompatible intermediate caches.
    font_identity=[(name,Path(settings.font_file(name)[0]).name,settings.font_file(name)[1]) for name in settings.FONTS]
    return digest([portable(parts),encoding.plan().intermediate.signature(),platform.system(),font_identity])


def plan_render(script, root, timeline, shots, picks):
    """The render as independent jobs. Every shot and chapter card becomes one clip whose file name is a digest of
    everything that shapes it, so a clip already on disk at full length is reused and only changed shots render.
    Returns (the shots of each chapter, with their clip paths and the chapter card inserted first, and the jobs
    still to render). Writes nothing: prune and usage read the same plan to tell current clips from stale ones."""
    work = root / 'render'
    jobs = []
    by_chapter = {}
    for shot in shots:
        by_chapter.setdefault(shot['chapter'], []).append(shot)
    for chapter_shots in by_chapter.values():
        for k, shot in enumerate(chapter_shots):
            pick = picks[str(shot['index'])]
            seconds = shot['end'] - shot['start'] + (XF if k < len(chapter_shots) - 1 else 0) + 2 / FPS
            if pick['kind'] == 'graphic':
                spec = synced(pick['graphic'], shot_words(shot, timeline, root), f"shot {shot['index'] + 1}")
                out = work / f"shot_{shot_label(shot)}_{render_cache_digest([spec, graphics.VERSION, round(seconds, 3), pick.get('backdrop')])}.mp4"
                shot['clip'], shot['clip_seconds'] = out, seconds
                if not clip_ready(out, seconds):
                    jobs.append((spec, out, seconds, pick.get('backdrop'), 'graphic'))
                continue
            motion = shot['visual'].get('motion')
            if motion is None and pick['kind'] == 'image':
                with Image.open(pick['local_path']) as im:
                    tall = im.width / im.height < 1.05
                # alternate camera moves by beat, so adding a shot elsewhere doesn't change (and re-render) others
                motion = None if tall else MOTIONS[(shot['beats'][0] + shot.get('part', 0)) % len(MOTIONS)]
            out = work / f"shot_{shot_label(shot)}_{render_cache_digest([pick['id'], round(seconds, 3), motion])}.mp4"
            shot['clip'], shot['clip_seconds'] = out, seconds
            if not clip_ready(out, seconds):
                jobs.append((pick['local_path'], out, seconds, motion, pick['kind']))
    chapters = script['chapters']
    numbering = 0 if chapters[0].get('card', False) else -1
    for ci, chapter_shots in by_chapter.items():               # each chapter card is its own short clip
        first = next(b for b in timeline['beats'] if b['chapter'] == ci)
        if 'card_start' not in first:
            continue
        pick = picks[str(chapter_shots[0]['index'])]
        backdrop = None
        if pick['kind'] != 'graphic':
            backdrop = str(Path(pick['local_path']).with_suffix('.jpg'))
        spec = dict(type='chapter', kicker=f'CHAPTER {roman(ci + 1 + numbering)}', text=chapters[ci]['title'])
        seconds = chapter_shots[0]['start'] - first['card_start'] + XF + 2 / FPS
        out = work / f"card_{ci:02d}_{render_cache_digest([spec, graphics.VERSION, round(seconds, 3), backdrop])}.mp4"
        if not clip_ready(out, seconds):
            jobs.append((spec, out, seconds, backdrop, 'graphic'))
        chapter_shots.insert(0, dict(index=-1, chapter=ci, start=first['card_start'], end=chapter_shots[0]['start'],
                                     clip=out, clip_seconds=seconds))
    return by_chapter, jobs


def subtitle_style():
    return (f'FontName={settings.get().subtitle_font},FontSize=18,Bold=1,PrimaryColour=&H00FFFFFF,'
            'OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,Outline=2.2,Shadow=1,Alignment=2,'
            'MarginV=30,MarginL=60,MarginR=60')


def chapter_subtitles(cues, start, end):
    """The captions on screen inside one chapter, as SRT text shifted to the chapter's own clock (a cue crossing a
    chapter boundary is clipped, so each chapter can burn in its own subtitles)."""
    inside = [(max(a, start) - start, min(b, end) - start, text) for a, b, text in cues if b > start and a < end]
    return ''.join(f'{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n' for n, (a, b, text) in enumerate(inside, 1))


def run_render_jobs(jobs, resources, opts):
    """Render shot clips. One job at a time runs inline (its frames are drawn on several threads); more run in
    worker processes, and a new one starts only while enough memory is available."""
    jobs = [(*job, opts) for job in jobs]
    if not jobs:
        return
    print(f'Rendering {len(jobs)} shots: {resources.render_jobs} at a time, {resources.frame_threads} drawing '
          f"thread{'s' if resources.frame_threads > 1 else ''} each, {opts['encoder'].name}", flush=True)
    done = 0

    def progress():
        if done % 10 == 0 or done == len(jobs):
            print(f'  {done}/{len(jobs)} shots rendered', flush=True)

    if resources.render_jobs <= 1:
        for job in jobs:
            financial.check()
            render_shot(job)
            done += 1
            progress()
        return
    import monitor
    from concurrent.futures import FIRST_COMPLETED, wait
    pool = ProcessPoolExecutor(max_workers=resources.render_jobs)
    try:
        queue, pending = list(jobs), set()
        while queue or pending:
            financial.check()
            while queue and len(pending) < resources.render_jobs:
                free = monitor.available_memory_gb()
                if pending and free is not None and free < resources.min_free_memory_gb:
                    break                                   # let a running job finish and free its memory first
                pending.add(pool.submit(render_shot, queue.pop(0)))
            finished, pending = wait(pending, timeout=5, return_when=FIRST_COMPLETED)
            for future in finished:
                future.result()
                done += 1
                progress()
    except BaseException:
        workers_to_stop = list((getattr(pool, '_processes', None) or {}).values())
        pool.shutdown(wait=False, cancel_futures=True)
        for worker in workers_to_stop:   # stop workers mid-shot
            worker.terminate()
        raise
    pool.shutdown()


def chapter_keys(chapter_shots, length, first, last, plan, srt_text):
    """(clean key, subtitled key). The clean key is unchanged from before the encoder work when the clips are encoded
    the old way, so existing productions keep their assembled chapters."""
    parts = ([[s['clip'].name, round(s['start'], 3), round(s['end'], 3)] for s in chapter_shots]
             + [round(length, 3), first, last, XF])
    clean = digest(parts + ([] if plan.intermediate == encoding.LEGACY_INTERMEDIATE else
                            [plan.intermediate.signature()]))
    return clean, digest([clean, plan.final.signature(), srt_text, subtitle_style()])


def assemble_chapter(chapter_shots, length, fade_in, fade_out, plan, work, clean=None, subtitled=None, srt=None):
    """Crossfade a chapter's clips in one ffmpeg pass. It can write the clean picture (for Shorts and QA), the
    subtitled picture (the deliverable, joined later without re-encoding), or both from the same decoded frames."""
    inputs, filters, offset, label = [], [], 0.0, '0:v'
    for k, shot in enumerate(chapter_shots):
        inputs += [*plan.decode_args(), '-i', shot['clip']]
        if k:
            offset += chapter_shots[k - 1]['end'] - chapter_shots[k - 1]['start']
            filters.append(f'[{label}][{k}:v]xfade=transition=fade:duration={XF}:offset={offset:.3f}[x{k}]')
            label = f'x{k}'
    filters.append(f'[{label}]fade=t=in:st=0:d={fade_in},fade=t=out:st={length - fade_out:.3f}:d={fade_out}[faded]')
    clean_label = subs_source = '[faded]'
    if clean and subtitled:
        filters.append('[faded]split=2[clean][forsubs]')
        clean_label, subs_source = '[clean]', '[forsubs]'
    if subtitled:
        filters.append(f"{subs_source}subtitles=filename={srt.name}:force_style='{subtitle_style()}'[subbed]")
    outputs = []
    if clean:
        outputs += ['-map', clean_label, '-t', f'{length:.3f}', '-r', FPS, *plan.intermediate.args(), clean]
    if subtitled:
        outputs += ['-map', '[subbed]', '-t', f'{length:.3f}', '-r', FPS, *plan.final.args(), subtitled]
    started = time.time()
    ffmpeg(*plan.filter_args(), *inputs, '-filter_complex', ';'.join(filters), *outputs, cwd=work, media=length,
           what=f'assembling {Path(clean or subtitled).name}')
    if clean:
        encoding.log_encode('chapter', plan.intermediate, length, started)
    if subtitled:
        encoding.log_encode('final', plan.final, length, started)


def step_render(script, root, workers=None):
    from compliance.runtime import record_render_environment
    record_render_environment()
    import doctor
    doctor.require_ffmpeg()                                  # fail in seconds, not after an hour of rendering
    resources = settings.resources()
    if workers:
        resources = dataclasses.replace(resources, render_jobs=workers)
    plan = encoding.plan(settings.get(), resources)
    print(f'Profile {resources.profile}: {plan.describe()}', flush=True)
    timeline = json.loads((root / 'timeline.json').read_text())
    shots = shots_of(script, timeline, root)
    picks = json.loads((root / 'visuals/picks.json').read_text())
    missing = [s['index'] + 1 for s in shots if str(s['index']) not in picks]
    if missing:
        raise ProductionError(f'Shots without visuals: {missing}. Fix the script and rerun visuals.')
    work = root / 'render'
    work.mkdir(exist_ok=True)
    by_chapter, jobs = plan_render(script, root, timeline, shots, picks)
    planned_outputs={job[1] for job in jobs}
    reused=[shot for group in by_chapter.values() for shot in group if shot['clip'] not in planned_outputs]
    if reused:
        financial.cache_hit('ffmpeg','render_segment',{'rendered_video_seconds':sum(shot['clip_seconds'] for shot in reused),'segments':len(reused)})
    chapters = script['chapters']
    run_render_jobs(jobs, resources, dict(encoder=plan.intermediate, frame_threads=resources.frame_threads,
                                          filter_args=plan.filter_args(complex_graph=False),
                                          decode=plan.decode_args()))
    short = [f"{s['clip'].name} ({video_seconds(s['clip']):.2f} of {s['clip_seconds']:.2f} s)"
             for shots_ in by_chapter.values() for s in shots_ if not clip_ready(s['clip'], s['clip_seconds'])]
    if short:
        raise ProductionError(f'Clips rendered short: {short}. Delete them and rerun render.')
    cues = manifests.parse_srt((root / 'captions.srt').read_text())
    per_chapter = plan.final_pass == 'chapters'

    def build(ci, chapter_shots):
        length = chapter_shots[-1]['end'] - chapter_shots[0]['start']
        start = chapter_shots[0]['start']
        clean, subtitled = work / f'chapter_{ci:02d}.mp4', work / f'chapter_{ci:02d}_sub.mp4'
        srt = work / f'chapter_{ci:02d}.srt'
        srt_text = chapter_subtitles(cues, start, start + length)
        clean_key, sub_key = chapter_keys(chapter_shots, length, ci == 0, ci == len(chapters) - 1, plan, srt_text)
        clean_stamp, sub_stamp = clean.with_suffix('.key'), subtitled.with_suffix('.key')
        need_clean = not (clean_stamp.exists() and clean_stamp.read_text() == clean_key and
                          clip_ready(clean, length, 0.05))
        need_sub = per_chapter and not (sub_stamp.exists() and sub_stamp.read_text() == sub_key and
                                        clip_ready(subtitled, length, 0.05))
        if not (need_clean or need_sub):
            print(f'  chapter {ci + 1}/{len(chapters)} reused ({length:.1f}s)', flush=True)
            return clean, subtitled
        if need_sub:
            srt.write_text(srt_text)
        targets = {}
        if need_clean:
            clean_stamp.unlink(missing_ok=True)
            targets['clean'] = clean.with_name(clean.stem + '.part.mp4')
        if need_sub:
            sub_stamp.unlink(missing_ok=True)
            targets['subtitled'] = subtitled.with_name(subtitled.stem + '.part.mp4')
        assemble_chapter(chapter_shots, length, 1.2 if ci == 0 else 0.6, 2.5 if ci == len(chapters) - 1 else 0.6,
                         plan, work, targets.get('clean'), targets.get('subtitled'), srt)
        for kind, part in targets.items():
            got = video_seconds(part)
            if got < length - 0.05:                   # never let a short chapter shift everything after it
                raise ProductionError(f'chapter {ci + 1} ({kind}) came out {got:.2f} s, expected {length:.2f} s; '
                                      'check its clips')
        if need_clean:
            targets['clean'].replace(clean)
            clean_stamp.write_text(clean_key)
        if need_sub:
            targets['subtitled'].replace(subtitled)
            sub_stamp.write_text(sub_key)
        print(f"  chapter {ci + 1}/{len(chapters)} assembled ({length:.1f}s: {' + '.join(targets)})", flush=True)
        return clean, subtitled

    if resources.chapter_jobs > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(resources.chapter_jobs) as pool:
            built = list(pool.map(lambda item: build(*item), by_chapter.items()))
    else:
        built = [build(ci, chapter_shots) for ci, chapter_shots in by_chapter.items()]
    (work / 'chapters.txt').write_text(''.join(f"file '{clean.name}'\n" for clean, _ in built))
    total = timeline['total']
    visuals_key = digest([clean.with_suffix('.key').read_text() for clean, _ in built])
    visuals_stamp = work / 'visuals.key'
    if not (visuals_stamp.exists() and visuals_stamp.read_text() == visuals_key and
            clip_ready(work / 'visuals.mp4', total, 0.05)):
        ffmpeg('-f', 'concat', '-safe', 0, '-i', 'chapters.txt', '-c', 'copy', 'visuals.part.mp4', cwd=work, media=total)
        if not clip_ready(work / 'visuals.part.mp4', total, 0.05):
            raise ProductionError('assembled clean picture is incomplete')
        (work / 'visuals.part.mp4').replace(work / 'visuals.mp4')
        visuals_stamp.write_text(visuals_key)
    if video_seconds(work / 'visuals.mp4') < total - 0.5:
        raise ProductionError(f"picture is {video_seconds(work / 'visuals.mp4'):.1f} s but the narration is {total:.1f} s")
    from production.music import enabled as generated_music
    tracks = ([step_score(script, root)] if generated_music(script) else
              [settings.get().project_root / t for t in script.get('music', [])])  # relative to the project
    def source_digest(path):
        sha = hashlib.sha256()
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                sha.update(chunk)
        return sha.hexdigest()

    output = root / f"{script['slug']}.mp4"
    export_stamp = work / 'export.json'
    export_key = digest([2, plan.final_pass, plan.final.signature(),
                         [sub.with_suffix('.key').read_text() if per_chapter else
                          clean.with_suffix('.key').read_text() for clean, sub in built],
                         source_digest(root / 'narration.wav'), source_digest(root / 'captions.srt'),
                         [source_digest(track) for track in tracks], script.get('music_volume', 0.32), total])
    def output_stat():
        st = output.stat()
        return [st.st_size, st.st_mtime_ns]
    if export_stamp.exists() and output.exists():
        try:
            stamp = json.loads(export_stamp.read_text())
        except (OSError, ValueError):
            stamp = {}
        if stamp.get('key') == export_key and stamp.get('output_stat') == output_stat() and clip_ready(output, total):
            financial.cache_hit('ffmpeg','final_export',{'rendered_video_seconds':total})
            print(f'Final export reused: {output}')
            return
    bed = music_bed(tracks, total, work / 'music_bed.wav')
    shutil.copyfile(root / 'captions.srt', work / 'captions.srt')
    voice = '[1:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[voice][key]'
    if bed:
        audio = (f'{voice};[2:a]volume={script.get("music_volume", 0.32)},afade=t=in:d=2,'
                 f'afade=t=out:st={total - 5:.2f}:d=5[music];'
                 '[music][key]sidechaincompress=threshold=0.012:ratio=9:attack=20:release=450[ducked];'
                 '[voice][ducked]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]')
        music_input = ['-i', bed.name]
    else:
        audio = f'{voice};[key]anullsink;[voice]loudnorm=I=-14:TP=-1.5:LRA=11[a]'
        music_input = []
    output = root / f"{script['slug']}.mp4"
    part = output.with_name(output.stem + '.part.mp4')
    started = time.time()
    if per_chapter:
        # the subtitled chapters already are the final picture: join them without re-encoding, encode only the sound
        (work / 'final_chapters.txt').write_text(''.join(f"file '{sub.name}'\n" for _, sub in built))
        ffmpeg('-f', 'concat', '-safe', 0, '-i', 'final_chapters.txt', '-i', root / 'narration.wav', *music_input,
               '-filter_complex', audio, '-map', '0:v', '-map', '[a]', '-t', f'{total:.3f}', '-c:v', 'copy',
               *(['-tag:v', 'hvc1'] if plan.final.codec == 'hevc' else []), '-c:a', 'aac', '-b:a', '256k',
               '-ar', '48000', '-movflags', '+faststart', part, cwd=work, media=total, what='joining the final video')
        encoding.log_encode('mux', 'copy', total, started)
    else:                                             # legacy: one full-length re-encode that burns the subtitles
        ffmpeg('-i', 'visuals.mp4', '-i', root / 'narration.wav', *music_input,
               '-filter_complex', f"[0:v]subtitles=filename=captions.srt:force_style='{subtitle_style()}'[v];{audio}",
               '-map', '[v]', '-map', '[a]', '-t', f'{total:.3f}', *plan.final.args(), '-c:a', 'aac', '-b:a', '256k', '-ar', '48000', '-movflags', '+faststart', part,
               cwd=work, media=total, what='encoding the final video')
        encoding.log_encode('final', plan.final, total, started)
    if video_seconds(part) < total - 0.5:
        raise ProductionError(f'final picture is {video_seconds(part):.1f} s of {total:.1f} s; not publishing {part.name}')
    part.replace(output)
    save_json(export_stamp, dict(key=export_key, output_stat=output_stat()))
    print(f'Finished: {output}')


# ---------------------------------------------------------------- kit

FREE_LICENSES = {'public domain', 'pixabay content license', 'pdm', 'cc0', 'cc0 1.0', 'public domain mark', 'original'}


def credit_link(pick):
    """A short permanent link to the file page when we know its Commons page id, else the full page URL."""
    if pick.get('pageid') and 'commons.wikimedia.org' in pick['source']:
        return f"https://commons.wikimedia.org/?curid={pick['pageid']}"
    return pick['source']


def credit_lines(picks, keys, title_chars=34):
    """Creative Commons attribution (title, creator, link, licence, and whether we cropped it) for every
    distinct CC source among these picks, grouped under one heading per licence. Short page links and
    shared licence headings keep 25+ credits inside YouTube's 5000-byte description limit."""
    groups, seen = {}, set()
    cropped = {picks[k]['source'] for k in keys if picks[k].get('crop')}   # CC BY asks us to say we changed it
    for k in sorted(keys, key=int):
        p = picks[k]
        if p['license'].lower() in FREE_LICENSES or p['source'] in seen:
            continue
        seen.add(p['source'])
        title = re.sub(r'\.(jpe?g|png|tiff?)$', '', re.sub(r'^File:', '', str(p['title'])), flags=re.I)
        title = re.sub(r'\s*-\s*panoramio\b', '', title)
        if len(title) > title_chars:
            title = title[:title_chars].rsplit(' ', 1)[0] + '…'
        lic = 'CC BY' if p['license'] == 'by' else p['license']
        note = ' (cropped)' if p['source'] in cropped else ''
        artist = re.sub(r' from [A-Z][^;]*$', '', p.get('artist') or 'Unknown')   # Flickr adds "from <place>"
        groups.setdefault(lic, []).append(f"- {title}{note}, {artist}: {credit_link(p)}")
    return [line for lic in sorted(groups) for line in (f'{lic}:', *groups[lic])]


def step_kit(script, root):
    timeline = json.loads((root / 'timeline.json').read_text())
    picks = json.loads((root / 'visuals/picks.json').read_text())
    chapters = '\n'.join(f'{int(t // 60)}:{int(t % 60):02d} {script["chapters"][c]["title"]}'
                         for c, t in enumerate(chapter_starts(timeline)))
    def describe(title_chars):
        credits = credit_lines(picks, picks, title_chars)
        return '\n'.join([
            script.get('summary', ''), '', 'Chapters', chapters, '',
            script.get('cta', 'Subscribe to Gilded Echo for more history documentaries.'), '',
            script.get('disclosure', 'AI-assisted narration. See the compliance package for visual classifications and disclosure review.'),
            f"Music: {script.get('music_credit', 'See compliance package for music source and licence information.')}", '',
            *(['Sources', *[f'- {src}' for src in script['sources']], ''] if script.get('sources') else []),
            *(['Image credits (Creative Commons Attribution):', *credits,
               'See the compliance package for all other asset sources, classifications and restrictions.', ''] if credits else []),
            ' '.join(script.get('hashtags', ['#History', '#Documentary']))]).replace('<', '').replace('>', '')
    # YouTube caps descriptions at 5000: shorten credit titles (creator, licence and link always stay) to fit
    for title_chars in (34, 28, 22, 16):
        description = describe(title_chars)
        if len(description.encode()) <= 5000:
            break
    size = len(description.encode())
    kit = ['# YouTube upload kit: ' + script['title'], '',
           f"**Video:** `{script['slug']}.mp4`", '', '## Title options',
           *[f'{n}. {t}' for n, t in enumerate(script.get('titles', [script['title']]), 1)], '',
           f'## Description ({size} of 5000 bytes)', '```', description, '```', '',
           '## Tags', '```', ', '.join(script.get('tags', [])), '```']
    thumbs = sorted((root / 'thumbnails').glob('*.jpg')) if (root / 'thumbnails').is_dir() else []
    if thumbs:
        kit += ['', '## Thumbnails (1280x720)', *[f'- `thumbnails/{t.name}`' for t in thumbs],
                'Upload one, then add the others in YouTube Studio > Test & Compare.']
    kit += publishing_sections(script)
    (root / 'youtube_upload.md').write_text('\n'.join(kit))
    print(f"Kit: {root / 'youtube_upload.md'} (description {size} bytes)")
    (root / 'description.txt').write_text(description)          # paste as is into YouTube Studio
    if size > 5000:
        print('WARNING: description exceeds 5000 bytes; shorten credits or summary')
    # the paper trail: attribution, research, subtitles, schedule
    rows = manifests.attribution_manifest(picks, shots_of(script, timeline, root))
    manifests.write_attribution(rows, root)
    review = [r['shot'] for r in rows if r['licence_status'] == 'review']
    print(f"Attribution: {len(rows)} outside assets -> attribution.json/.csv" +
          (f'; NEEDS REVIEW: shots {review}' if review else ''))
    if script.get('research'):
        report = manifests.write_research(script['research'], root, script['title'])
        print(f"Research: {len(script['research'])} claims -> {report.name}")
    (root / 'captions.vtt').write_text(manifests.srt_to_vtt((root / 'captions.srt').read_text()))
    (root / 'publishing_schedule.md').write_text(publishing_schedule(script))
    print('Subtitles: captions.srt + captions.vtt; schedule: publishing_schedule.md')


def publishing_sections(script):
    """The parts of the upload kit that aren't the description: packaging, engagement, end screen."""
    out = []
    if script.get('title_candidates'):
        out += ['', '## All title candidates', *[f'{n}. {t}' for n, t in enumerate(script['title_candidates'], 1)],
                '', 'The first list above holds the three recommended for testing.']
    if script.get('thumbnail_concepts'):
        out += ['', '## Title and thumbnail pairs']
        for n, c in enumerate(script['thumbnail_concepts'], 1):
            out += [f"### {n}. `{c['file']}`: \"{c['text']}\"", f"- Pair with title: **{c['pair_title']}**",
                    f"- Image: {c['image']}", f"- Why it works: {c['appeal']}", f"- Composition prompt: {c['prompt']}", '']
        out.append('The first pair is the recommended default; test the others with Test & Compare.')
    for key, title in (('pinned_comment', 'Pinned comment'), ('community_post', 'Community post')):
        if script.get(key):
            out += ['', f'## {title}', '```', script[key], '```']
    if script.get('end_screen'):
        e = script['end_screen']
        out += ['', '## End screen', f"- Video: **{e['video']}** ({e['why']})", *[f'- {x}' for x in e.get('elements', [])]]
    if script.get('playlist'):
        out += ['', '## Playlist', f"Add to **{script['playlist']}**."]
    if script.get('related_documentaries'):
        out += ['', '## Next documentaries in this cluster', *[f'- {t}' for t in script['related_documentaries']]]
    out += ['', '## Disclosure settings',
            '- Description states the AI narration voice (above).',
            '- Review the compliance package and actual footage/voice before selecting the destination AI disclosure setting. '
            'Do not present synthetic reconstructions as genuine archive or imply an actual person spoke synthetic narration.',
            '- Subtitles: upload `captions.srt` (or `.vtt`) as English captions as well; the video already has them burned in.']
    return out


def publishing_schedule(script):
    plan = script.get('publish', {})
    lines = [f"# Publishing schedule: {script['title']}", '',
             'Proposed dates. Nothing is published automatically: each upload needs a final human review.', '',
             '| When | What | Notes |', '|---|---|---|',
             f"| {plan.get('documentary', 'next free long-form slot')} | Documentary: **{script.get('titles', [script['title']])[0]}** | "
             'Test & Compare with the three thumbnails; pin the comment; add end screen and playlist |']
    start = plan.get('shorts_start')
    for n, spec in enumerate(script.get('shorts', []), 1):
        when = start
        if start:
            import datetime as dt
            when = (dt.date.fromisoformat(start) + dt.timedelta(days=n - 1)).isoformat() + ' ' + plan.get('shorts_time', '')
        lines.append(f"| {when or f'day {n} after the documentary'} | Short {n}: {spec['title']} | Related video: the documentary |")
    if script.get('community_post'):
        lines.append('| Documentary day + 2 | Community post (poll) | Text in youtube_upload.md |')
    if plan.get('note'):
        lines += ['', plan['note']]
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------- shorts

SW, SH = 1080, 1920            # vertical Shorts frame
FG_Y = 640                     # top edge of the 16:9 picture inside it
CAPTION_Y = 1390               # caption centre, above the Shorts title/button overlay
SHORT_TAIL = 1.4               # music-only seconds after the last word
# Every Short ends by sending viewers to the documentary. A Short's own "cta" (fitted to its cliffhanger)
# wins; otherwise these rotate so a channel's Shorts don't all end on an identical line.
SHORT_CTAS = [
    "But that's only the beginning of the story. Watch the full documentary, linked below, to discover how it all unfolded.",
    "And that was just one chapter. The full documentary, linked below, tells the whole story.",
    "There's much more to this story. Watch the full documentary, linked below, to see how it all played out.",
    "To find out what happened next, watch the full documentary, linked below.",
    "That's only part of the story. The full documentary is linked below.",
    "Want the whole story? Watch the full documentary, linked below.",
]
CTA_GAP, CTA_TAIL = 0.45, 1.1  # pause before the call to action; music after it


def ass_time(t):
    cs = max(0, round(t * 100))
    return f'{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}'


def short_chunks(words, max_words=3, max_chars=18):
    """Group words into short caption pops; a chunk always ends at punctuation."""
    chunks, current = [], []
    for w in words:
        if current and (len(current) == max_words or len(' '.join(x['text'] for x in current + [w])) > max_chars):
            chunks.append(current)
            current = []
        current.append(w)
        if re.search(r'[.,;:!?…]["”’)]?$', w['text']):
            chunks.append(current)
            current = []
    if current:
        chunks.append(current)
    return chunks


def short_captions(words):
    """ASS events for word-by-word captions: the spoken word lights up gold."""
    gold = '&H{:02X}{:02X}{:02X}&'.format(*reversed(graphics.GOLD))
    white = '&H{:02X}{:02X}{:02X}&'.format(*reversed(graphics.WHITE))
    chunks = short_chunks([dict(w, text=re.sub(r'[{}\\]', '', w['text'])) for w in words])
    events = []
    for k, chunk in enumerate(chunks):
        end = chunk[-1]['end'] + 0.35
        if k + 1 < len(chunks):
            end = max(min(end, chunks[k + 1][0]['start']), chunk[-1]['start'] + 0.1)
        for i, w in enumerate(chunk):
            until = chunk[i + 1]['start'] if i + 1 < len(chunk) else end
            pop = r'{\fscx108\fscy108\t(0,90,\fscx100\fscy100)}' if i == 0 else ''
            text = ' '.join(f'{{\\c{gold}}}{x["text"]}{{\\c{white}}}' if j == i else x['text'] for j, x in enumerate(chunk))
            events.append(f'Dialogue: 0,{ass_time(w["start"])},{ass_time(until)},Cap,,0,0,0,,'
                          f'{{\\pos({SW // 2},{CAPTION_Y})}}{pop}{text}')
    head = ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {SW}', f'PlayResY: {SH}', 'WrapStyle: 0', '',
            '[V4+ Styles]',
            'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
            'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, '
            'MarginR, MarginV, Encoding',
            f'Style: Cap,Avenir Next Heavy,78,{white},{white},&H00000000,&H78000000,0,0,0,0,100,100,0,0,1,6,2,5,110,110,0,1',
            '', '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    return '\n'.join(head + events) + '\n'


def short_header(kicker, headline, out):
    """Transparent overlay: gold kicker and a bold headline above the picture."""
    layer = Image.new('RGBA', (SW, SH), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    lines = headline.upper().split('\n')
    size = min(graphics.fit_font(d, line, 'heavy', 88, SW - 140, tracking=1).size for line in lines)
    fnt, lh = graphics.font('heavy', size), round(size * 1.12)
    baselines = [FG_Y - 64 - (len(lines) - 1 - i) * lh for i in range(len(lines))]
    graphics.centered(d, baselines[0] - size - 26, kicker.upper(), graphics.font('medium', 32),
                      graphics.rgba(graphics.GOLD, 1), tracking=8, cx=SW / 2)
    for y, line in zip(baselines, lines):
        graphics.centered(d, y, line, fnt, graphics.rgba(graphics.WHITE, 1), tracking=1, cx=SW / 2)
    layer.save(out)


def short_cta_voice(script, text, out_dir, stem, state):
    """Voice a Short's call to action (cached); returns the wav, its word timings and its length."""
    spoken = apply_lexicon(text, script.get('lexicon', {}))
    voice, speed = script.get('voice', 'bm_george'), script.get('speed', 0.95)
    key = voice_cache_key(spoken, voice, speed, script.get('lang', 'b'))
    wav, meta = out_dir / f'{stem}_cta.wav', out_dir / f'{stem}_cta.json'
    cached = cached_voice(wav, meta, key)
    from compliance.provenance import runtime_use,voice_cache_receipt,cached_voice_revisions
    if cached is not None:
        model_rev,voice_rev=cached_voice_revisions(meta,wav,voice)
        runtime_use('model','kokoro',provider_id='kokoro-82m',revision=model_rev)
        runtime_use('voice',voice,provider_id='kokoro-voice-bm_george' if voice=='bm_george' else 'kokoro-voice-unspecified',revision=voice_rev)
        financial.cache_hit('kokoro','narration',{'narration_characters':len(spoken),'narration_requests':1})
        audio, words = cached
    else:
        if 'pipeline' not in state:
            from compliance.registry import check_model
            check_model('kokoro')
            check_model('kokoro-voice-bm_george' if voice=='bm_george' else 'kokoro-voice-unspecified')
            from kokoro import KPipeline
            state['pipeline'] = KPipeline(lang_code=script.get('lang', 'b'),
                                          device=settings.resolve_device(settings.get().tts_device))
        audio, words = synthesize(state['pipeline'], spoken, voice, speed)
        words = fill_times(words)
        write_audio_atomic(wav, audio, RATE)
        save_json(meta, dict(key=key, words=words,compliance_provenance=voice_cache_receipt(wav,voice)))
    return wav, words, len(audio) / RATE


def short_poster(script, root):
    """The documentary's thumbnail, shown as a poster on each Short's end card (None if there isn't one)."""
    if script.get('short_poster'):
        return Path(script['short_poster'])
    found = sorted((root / 'thumbnails').glob('*.jpg'))
    return found[0] if found else None


def short_end_card(title, out, poster=None):
    """Transparent overlay for the call to action: the documentary's thumbnail (or its title) over the
    picture, labelled as the full documentary, with a gold arrow pointing down to the Related-video link."""
    layer = Image.new('RGBA', (SW, SH), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    pic_h = round(SW * 9 / 16)
    gold = graphics.rgba(graphics.GOLD, 1)
    if poster and Path(poster).exists():
        art = ImageOps.fit(Image.open(poster).convert('RGB'), (SW, pic_h), Image.Resampling.LANCZOS)
        layer.paste(art, (0, FG_Y))
        d.rectangle([0, FG_Y, SW - 1, FG_Y + pic_h - 1], outline=gold, width=5)
        label = 'FULL DOCUMENTARY'
        lf = graphics.font('demi', 30)
        lw = graphics.text_width(d, label, lf, tracking=6)
        d.rectangle([26, FG_Y + 26, 26 + lw + 40, FG_Y + 82], fill=(10, 10, 10, 235))
        graphics.draw_text(d, 46, FG_Y + 66, label, lf, gold, tracking=6)
        ay = FG_Y + pic_h + 34
    else:
        d.rectangle([0, FG_Y, SW, FG_Y + pic_h], fill=(8, 8, 8, 245))
        graphics.centered(d, FG_Y + 140, 'THE FULL DOCUMENTARY', graphics.font('medium', 34), gold, tracking=10, cx=SW / 2)
        fnt = graphics.font('serif', 66)
        lines = graphics.wrap(d, title, fnt, SW - 170)[:3]
        for i, line in enumerate(lines):
            graphics.centered(d, FG_Y + 240 + i * 82, line, fnt, graphics.rgba(graphics.WHITE, 1), cx=SW / 2)
        ay = FG_Y + 240 + len(lines) * 82 + 110
    d.polygon([(SW / 2 - 34, ay), (SW / 2 + 34, ay), (SW / 2, ay + 34)], fill=gold)
    layer.save(out)


def short_window(spec, timeline):
    """Audio window [t0, t1] for a Short, the clean picture range inside it, and where speech stops."""
    beats = timeline['beats']
    a, b = spec['beats']
    first, last = beats[a], beats[b]
    t0, cut = first['start'] - 0.2, last['speech_end'] + 0.05
    t1 = last['speech_end'] + spec.get('tail', SHORT_TAIL)
    # skip fades: the opening fade from black, the crossfade into this shot (from the previous shot or
    # a chapter card, XF long), and the chapter's fade-out before the next card
    v0 = 1.2 if a == 0 else first['start'] + XF + 0.05
    if b + 1 < len(beats):
        nxt = beats[b + 1]
        v1 = nxt['card_start'] - 0.6 if 'card_start' in nxt else nxt['start']
    else:
        v1 = timeline['total'] - 2.6
    return t0, t1, cut, max(v0, t0), min(v1, t1)


def step_shorts(script, root):
    timeline = json.loads((root / 'timeline.json').read_text())
    picks = json.loads((root / 'visuals/picks.json').read_text())
    shots = shots_of(script, timeline, root)
    visuals = root / 'render' / 'visuals.mp4'
    import doctor
    doctor.require_ffmpeg()
    plan = encoding.plan()
    if not visuals.exists():
        raise ProductionError('Render the documentary first (studio.py <script> render).')
    from production.music import enabled as generated_music
    music = step_score(script, root) if generated_music(script) else None
    out_dir = root / 'shorts'
    out_dir.mkdir(exist_ok=True)
    kicker = script.get('short_kicker', 'Gilded Echo')
    tags = script.get('short_hashtags', ['#Shorts', *script.get('hashtags', ['#History'])])
    kit = ['# Shorts upload kit: ' + script['title'], '',
           'Use the original vertical master and confirm current destination/account format eligibility.',
           'Set a related-documentary link using the destination controls where supported.',
           'Use the configured content calendar; complete editorial, rights and disclosure approval before upload.', '']
    import inference
    voice_state, cta_audio = {}, []
    try:
        with inference.local_slot():
            for n, spec in enumerate(script['shorts'], 1):
                stem = f"{n:02d}_{spec['slug']}"
                cta = spec.get('cta', SHORT_CTAS[(n - 1) % len(SHORT_CTAS)])
                cta_audio.append(short_cta_voice(script, cta, out_dir, stem, voice_state))
    finally:
        voice_state.clear()
        inference.release_unused_memory()
    source_audio_key = [file_content_digest(root / 'narration.wav'), file_content_digest(music) if music else None]
    poster = short_poster(script, root)
    for n, spec in enumerate(script['shorts'], 1):
        t0, _, cut, v0, v1 = short_window(spec, timeline)
        stem = f"{n:02d}_{spec['slug']}"
        cta = spec.get('cta', SHORT_CTAS[(n - 1) % len(SHORT_CTAS)])
        cta_wav, cta_words, cta_len = cta_audio[n - 1]
        cta_at = cut - t0 + CTA_GAP                    # the call to action follows the clip's last word
        seconds = cta_at + cta_len + CTA_TAIL
        t1 = t0 + seconds
        words = []
        for index in range(spec['beats'][0], spec['beats'][1] + 1):
            tl = timeline['beats'][index]
            offset = tl['start'] - t0
            words += [dict(w, start=w['start'] + offset, end=w['end'] + offset) for w in beat_words(tl, root)]
        words += [dict(w, start=w['start'] + cta_at, end=w['end'] + cta_at) for w in display_words(cta_words)]
        captions = short_captions(words)
        out = out_dir / f'{stem}.mp4'
        key = digest([spec, kicker, cta, round(cta_len, 3), round(t0, 3), round(t1, 3), round(v0, 3), round(v1, 3),
                      captions, script.get('music_volume', 0.32), bool(music), SW, SH, FG_Y, script['title'],
                      digest([poster.read_bytes().hex()]) if poster else None,
                      source_audio_key, file_content_digest(cta_wav),
                      [visuals.stat().st_size, visuals.stat().st_mtime_ns]]       # a re-rendered picture remakes Shorts
                     + ([] if plan.final_pass == 'full' else [plan.final.signature()]))
        stamp = out_dir / f'{stem}.key'
        fresh = not (out.exists() and stamp.exists() and stamp.read_text() == key and clip_ready(out, seconds))
        (out_dir / f'{stem}.ass').write_text(captions)
        (out_dir / f'{stem}.srt').write_text(''.join(      # plain captions to upload alongside (accessibility)
            f"{k}\n{srt_time(c['start'])} --> {srt_time(c['end'])}\n{c['text']}\n\n"
            for k, c in enumerate(caption_cues(words), 1)))
        short_header(spec.get('kicker', kicker), spec['headline'], out_dir / f'{stem}_header.png')
        short_end_card(script['title'], out_dir / f'{stem}_end.png', poster)
        video = (f'[0:v]setpts=PTS-STARTPTS,tpad=start_mode=clone:start_duration={v0 - t0:.3f}:'
                 f'stop_mode=clone:stop_duration={t1 - v1 + 0.5:.3f},split[a][b];'
                 f'[a]scale=-2:{SH},crop={SW}:{SH},scale=270:480,gblur=sigma=7,scale={SW}:{SH},'
                 'colorchannelmixer=rr=0.4:gg=0.4:bb=0.4[bg];'
                 f'[b]scale={SW}:-2[fg];[bg][fg]overlay=0:{FG_Y}[base];[base][1:v]overlay=0:0[top0];'
                 f'[4:v]format=rgba,fade=t=in:st={max(0.0, cta_at - 0.2):.3f}:d=0.45:alpha=1[end];'
                 '[top0][end]overlay=0:0[top];'
                 f'[top]subtitles=filename={stem}.ass,fps={FPS},format=yuv420p[v]')
        delay = round(cta_at * 1000)
        voice = (f'[2:a]aresample=48000,aformat=channel_layouts=stereo,volume=0:enable=\'gte(t,{cut - t0:.3f})\'[nar];'
                 f'[3:a]aresample=48000,aformat=channel_layouts=stereo,adelay={delay}|{delay}[cta];'
                 '[nar][cta]amix=inputs=2:duration=longest:normalize=0,asplit=2[voice][key]')
        if music:
            audio = (f'{voice};[5:a]aresample=48000,aformat=channel_layouts=stereo,'
                     f'volume={script.get("music_volume", 0.32)}[music];'
                     '[music][key]sidechaincompress=threshold=0.012:ratio=9:attack=20:release=450[ducked];'
                     '[voice][ducked]amix=inputs=2:duration=first:normalize=0,')
            music_input = ['-ss', f'{t0:.3f}', '-t', f'{seconds:.3f}', '-i', music]
        else:
            audio = f'{voice};[key]anullsink;[voice]'
            music_input = []
        audio += (f'afade=t=in:d=0.12,afade=t=out:st={seconds - 1.0:.3f}:d=1.0,'
                  'loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]')
        if not fresh:
            financial.cache_hit('ffmpeg','short_export',{'rendered_video_seconds':seconds})
        if fresh:
            started = time.time()
            ffmpeg(*plan.filter_args(), '-ss', f'{v0:.3f}', '-t', f'{v1 - v0:.3f}', '-i', visuals, '-i', f'{stem}_header.png',
                   '-ss', f'{t0:.3f}', '-t', f'{seconds:.3f}', '-i', root / 'narration.wav', '-i', cta_wav.name,
                   '-loop', '1', '-framerate', str(FPS), '-t', f'{seconds:.3f}', '-i', f'{stem}_end.png', *music_input,
                   '-filter_complex', f'{video};{audio}', '-map', '[v]', '-map', '[a]', '-t', f'{seconds:.3f}',
                   '-r', FPS, *plan.final.args(), '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart',
                   f'{stem}.part.mp4', cwd=out_dir, media=seconds, what=f'encoding Short {stem}')
            encoding.log_encode('short', plan.final, seconds, started)
            if not clip_ready(out_dir / f'{stem}.part.mp4', seconds):
                raise ProductionError(f'Short {stem} rendered incomplete; leaving the previous export intact')
            (out_dir / f'{stem}.part.mp4').replace(out)
            stamp.write_text(key)
        used = [str(s['index']) for s in shots if s['end'] > v0 and s['start'] < v1 and str(s['index']) in picks]
        credits = credit_lines(picks, used)
        description = '\n'.join([
            spec.get('description', ''), '', f"Full documentary: {script['title']} (linked above the title).", '',
            script.get('short_disclosure', 'Narration voiced with AI text-to-speech. '
                       "Sources and full credits are in the full documentary's description."),
            *(['', 'Image credits (Creative Commons Attribution):', *credits] if credits else []),
            '', ' '.join(spec.get('hashtags', tags))]).replace('<', '').replace('>', '')
        kit += [f'## {n}. {spec["title"]}', f'**File:** `shorts/{out.name}` ({seconds:.0f} s)', '',
                f'**Title:** {spec["title"]}', '', '**Description:**', '```', description, '```', '']
        warn = '  WARNING: over 60 s' if seconds > 60 else ''
        state = 'rendered' if fresh else 'up to date'
        print(f'  short {n}/{len(script["shorts"])}: {out.name} ({seconds:.1f}s, {state}){warn}', flush=True)
    thumbs = sorted((out_dir / 'thumbnails').glob('*.jpg'))
    if thumbs:
        kit += ['## Thumbnails (1080x1920)', 'One per Short, matched by number: ' +
                ', '.join(f'`thumbnails/{t.name}`' for t in thumbs) + '.', '',
                '- Use the matching cover where the current destination/account supports it.',
                '- Reuse the normal master. Create a cover-insert derivative only when the actual destination workflow requires it.',
                '', 'Made with `make_short_thumbnail.py` or the missing-cover package fallback.', '']
    (out_dir / 'shorts_upload.md').write_text('\n'.join(kit))
    print(f"Shorts kit: {out_dir / 'shorts_upload.md'}")


STEPS = ['voice', 'score', 'visuals', 'review', 'render', 'kit', 'shorts', 'package', 'qa', 'compliance', 'usage', 'cost', 'prune', 'all']


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('script', type=Path)
    parser.add_argument('step', choices=STEPS)
    parser.add_argument('--profile', choices=[*settings.PUBLIC_PROFILES, 'legacy'],
                        help='eco | balanced (default) | performance; overrides GILDED_ECHO_PROFILE')
    parser.add_argument('--contact', default=settings.secret('GILDED_ECHO_WIKIMEDIA_CONTACT') or settings.secret('GILDED_ECHO_CONTACT'))
    parser.add_argument('--only', default='', help='comma-separated shot numbers to re-pick (visuals)')
    parser.add_argument('--workers', type=int, help='render: shot clips rendered at once (overrides the profile)')
    parser.add_argument('--apply', action='store_true', help='prune: delete the stale clips (default: only list them)')
    parser.add_argument('--budget-usd',help='Finite production cap within the configured financial policy; existing caps require audited changes')
    args = parser.parse_args()
    if not os.environ.get('GILDED_ECHO_COMPLIANCE_CONTEXT'):
        os.environ['GILDED_ECHO_COMPLIANCE_CONTEXT']='commercial_content'
    if os.environ['GILDED_ECHO_COMPLIANCE_CONTEXT'] not in ('commercial_content','commercial_saas'):
        parser.error('Production context must be commercial_content or commercial_saas; personal-use mode cannot bypass provider licensing')
    if args.profile:                                   # through the environment, so worker processes see it too
        os.environ['GILDED_ECHO_PROFILE'] = args.profile
    if args.budget_usd is not None:os.environ['GILDED_ECHO_PRODUCTION_BUDGET_USD']=args.budget_usd
    if args.workers is not None:
        os.environ['GILDED_ECHO_WORKERS'] = str(args.workers)
    settings.get.cache_clear()
    try:
        config = settings.get()
        resources = settings.resources(config)
    except settings.ConfigError as exc:
        raise SystemExit(f'configuration error: {exc}')
    if resources.nice:
        os.nice(resources.nice)                        # lower priority for this run and its children (eco)
    script = json.loads(args.script.read_text())
    from content.packages import validate_keys
    validate_keys(script)
    root = config.output_root / script['slug']
    root.mkdir(parents=True, exist_ok=True)
    os.environ['GILDED_ECHO_RUN_DIR'] = str(root)       # process registry and lock (lifecycle.py)
    os.environ['GILDED_ECHO_ENCODE_LOG'] = str(root / 'encodes.jsonl')
    lifecycle.install_signal_handlers()
    try:
        lock = lifecycle.ProductionLock(root, args.step).acquire()
    except ProductionError as exc:
        raise SystemExit(str(exc))
    try:
        financial.attach(root, script['slug'])
    except Exception as exc:
        lock.release()
        raise SystemExit(f'financial configuration stopped production: {exc}') from None
    if lock.recovered:
        print(f'Recovered from an interrupted run: {lock.recovered}', flush=True)
    try:
        shutil.copyfile(args.script, root / 'script.json')
        only = {int(n) - 1 for n in args.only.split(',') if n.strip()}
        steps = ['voice', 'visuals', 'review', 'render', 'kit', 'shorts', 'package', 'qa'] if args.step == 'all' else [args.step]
        from production.preflight import require,EXPENSIVE,PreflightFailure
        if set(steps)&EXPENSIVE:
            try:
                require(script,root,steps,config=config,budget_usd=args.budget_usd,
                    tenant=os.environ.get('GILDED_ECHO_TENANT_ID','local'),production_id=os.environ.get('GILDED_ECHO_FINANCE_PRODUCTION'),
                    context=os.environ.get('GILDED_ECHO_COMPLIANCE_CONTEXT','commercial_content'),contact=args.contact,
                    benchmark=os.environ.get('GILDED_ECHO_CONTROLLED_BENCHMARK')=='1')
            except PreflightFailure as exc:
                from compliance.provenance import atomic_json
                preflight_report=json.loads((root/'preflight_report.json').read_text())
                budget_failures=[key for key in preflight_report['failed_checks'] if key.startswith('budget.')]
                if budget_failures:financial.ledger().block(os.environ['GILDED_ECHO_FINANCE_PRODUCTION'],'Preflight budget checks failed: '+', '.join(budget_failures))
                atomic_json(root/'.gilded_echo/preflight_stop.json',{'reason':'critical preflight failed'})
                raise SystemExit(str(exc)) from None
        for step in steps:                                 # render runs the score itself
            try:
                if step in ('usage', 'cost', 'prune','compliance'): # bookkeeping, not production work: not timed
                    run_step(step, script, root, args, parser, only)
                    continue
                context = dict(profile=resources.profile,
                               **(dict(workers=resources.render_jobs) if step == 'render' else {}))
                with timed(root, step, context), financial.stage(root, step):           # the log entry is written on exit, with what the step adds
                    context['finance_job'] = os.environ.get('GILDED_ECHO_FINANCE_JOB')
                    extra = run_step(step, script, root, args, parser, only)
                    context.update(extra or {})
                import inference
                inference.release_unused_memory()
            except ComplianceStop as exc:
                save_json(root/'.gilded_echo/compliance_stop.json',{'stage':step,'reason':str(exc)})
                raise SystemExit(f'{step} stopped: {exc}')
            except ProductionError as exc:
                raise SystemExit(f'{step} stopped: {exc}')
            except (KeyboardInterrupt, lifecycle.Cancelled):
                stopped = lifecycle.stop_registered(root)
                removed = lifecycle.remove_part_files(root)
                raise SystemExit(f'{step} cancelled; stopped {len(stopped)} ffmpeg processes, removed '
                                 f'{len(removed)} unfinished files. Rerun the step to resume from the finished clips.')
    finally:
        try:
            try:
                from compliance.reports import build_safe as build_compliance
                from content.packages import write as write_publishing_package
                package_failure=None
                try:write_publishing_package(script,root)
                except Exception:package_failure='publishing package preparation failed'
                timeline_path=root/'timeline.json'
                compliance_shots=shots_of(script,json.loads(timeline_path.read_text()),root) if timeline_path.exists() else None
                build_compliance(script,root,shots=compliance_shots,failure_reason=package_failure)
            except Exception as exc:
                print(f'Compliance package incomplete ({type(exc).__name__}); publication remains blocked.',flush=True)
            lifecycle.stop_registered(root)
            lifecycle.remove_part_files(root)
            from costs.reports import write_report as write_cost_report
            cost_report = write_cost_report(financial.ledger(), os.environ['GILDED_ECHO_FINANCE_PRODUCTION'])
            print(f"Cost report: {root / 'cost_report.json'}; "
                  f"coverage {'complete' if cost_report['coverage_complete'] else 'incomplete'}", flush=True)
            from production.reporting import write as write_production_reports
            write_production_reports(script,root,os.environ.get('GILDED_ECHO_PRODUCTION_ID') or script['slug'])
        finally:
            lock.release()


def machine_summary():
    """The hardware a step ran on, so logged times can be compared across machines (and priced)."""
    import os
    import platform
    import doctor
    memory = doctor.total_memory_gb()
    return f"{platform.system()} {platform.machine()}, {os.cpu_count()} cores" + (f', {memory:.0f} GB' if memory else '')


def timed(root, step, context=None):
    """Append each step's wall-clock time (and whether it finished) to production_log.json, with the machine it ran
    on and any step settings that change its speed (the render's worker count)."""
    import contextlib
    import datetime as dt
    import time

    import resource
    import monitor

    def cpu_now():
        own, kids = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
        return own.ru_utime + own.ru_stime + kids.ru_utime + kids.ru_stime

    @contextlib.contextmanager
    def block():
        start, cpu, status = time.time(), cpu_now(), 'failed'
        watch = monitor.Monitor(interval=2.0)
        try:
            with watch:
                yield
            status = 'ok'
        except (KeyboardInterrupt, lifecycle.Cancelled):
            status = 'cancelled'
            raise
        finally:
            log_path = root / 'production_log.json'
            log = json.loads(log_path.read_text()) if log_path.exists() else []
            log.append(dict(step=step, status=status, seconds=round(time.time() - start, 1),
                            cpu_seconds=round(cpu_now() - cpu, 1), peak_rss_mb=round(watch.peak_rss_mb),
                            finished=dt.datetime.now().isoformat(timespec='seconds'), machine=machine_summary(),
                            resources=watch.summary(),run_id=os.environ.get('GILDED_ECHO_CONTROLLED_RUN_ID'),
                            **(context or {})))
            save_json(log_path, log)
            if financial.active():
                financial.record_usage('resource_sample', {'cpu_seconds': log[-1]['cpu_seconds'],
                                       'peak_rss_mb': log[-1]['peak_rss_mb']}, metadata={'status':status},
                                       stage=step,job=(context or {}).get('finance_job'))
    return block()


def run_step(step, script, root, args, parser, only):
    if step == 'voice':
        step_voice(script, root)
    elif step == 'score':
        step_score(script, root)
    elif step == 'compliance':
        from compliance.reports import build
        return {'compliance_status':build(script,root)['status']}
    elif step == 'package':
        from content.packages import write
        result=write(script,root,derivatives=True)
        return {'content_items':len(result['items']),'published':False}
    elif step == 'visuals':
        if not args.contact and any((b.get('visual') or {}).get('commons') or (b.get('visual') or {}).get('query') or ((b.get('visual') or {}).get('graphic') or {}).get('backdrop') for b in beats_of(script)):
            parser.error('--contact is required for visuals (Wikimedia asks for it)')
        return step_visuals(script, root, args.contact, only)
    elif step == 'review':
        step_review(script, root)
    elif step == 'render':
        step_render(script, root, args.workers)
    elif step == 'shorts':
        step_shorts(script, root)
    elif step == 'qa':
        report=step_qa(script, root)
        if report['status']=='BLOCKED' or os.environ.get('GILDED_ECHO_CONTROLLED_BENCHMARK')=='1' and report['status']!='READY FOR HUMAN REVIEW':
            from compliance.provenance import atomic_json
            atomic_json(root/'.gilded_echo/quality_stop.json',{'status':'BLOCKED','reason':'Quality/editorial/compliance checks failed'})
            raise ProductionError('Quality checks are BLOCKED; see qa/qa_report.json. Completed work is preserved.')
        return {'qa_status':report['status'],'qa_score':report['total']}
    elif step == 'cost':
        from costs.reports import write_report
        write_report(financial.ledger(),os.environ['GILDED_ECHO_FINANCE_PRODUCTION'])
    elif step == 'usage':
        step_usage(script, root)
    elif step == 'prune':
        step_prune(script, root, args.apply)
    else:
        step_kit(script, root)


def visual_events(script, root, timeline, shots):
    """Moments the picture meaningfully changes: every cut and chapter card, plus each element an animated
    graphic reveals on its cue (a statement line, a bar, a verdict's claim and stamp, a counter landing).
    Camera moves over a still picture are not counted."""
    events = [b['card_start'] for b in timeline['beats'] if 'card_start' in b]
    for shot in shots:
        events.append(shot['start'])
        graphic = shot['visual'].get('graphic')
        if not graphic:
            continue
        try:
            spec = synced(graphic, shot_words(shot, timeline, root))
        except ValueError:
            continue
        length = shot['end'] - shot['start']
        events += [shot['start'] + t for t in spec.get('times') or [] if 0.5 < t < length]
    return sorted({round(e, 2) for e in events})


def step_qa(script, root):
    import qa
    timeline = json.loads((root / 'timeline.json').read_text())
    shots = shots_of(script, timeline, root)
    report = qa.run(script, root, shots, chapter_starts(timeline), visual_events(script, root, timeline, shots))
    print(f"QA: {report['status']}  score {report['total']}/100  "
          f"({len(report['blockers'])} blockers, {len(report['warnings'])} warnings) -> {root / 'qa/qa_report.md'}")
    for b in report['blockers']:
        print(f'  BLOCKER: {b}')
    return report


# ---------------------------------------------------------------- storage and usage

def render_inventory(script, root):
    """(stale file paths, bytes) in render/: clips the current render plan no longer uses."""
    import usage
    work = root / 'render'
    if not work.is_dir():
        return [], 0
    timeline = json.loads((root / 'timeline.json').read_text())
    shots = shots_of(script, timeline, root)
    picks = json.loads((root / 'visuals/picks.json').read_text())
    missing = [s['index'] + 1 for s in shots if str(s['index']) not in picks]
    if missing:
        raise ProductionError(f'shots {missing} have no visual, so the current render plan is unknown; '
                              'finish visuals before pruning')
    by_chapter, _ = plan_render(script, root, timeline, shots, picks)
    current = {s['clip'].name for chapter in by_chapter.values() for s in chapter}
    names = [p.name for p in work.iterdir() if p.is_file()]
    stale = [work / n for n in usage.stale_render_files(names, current, len(script['chapters']))]
    return stale, sum(p.stat().st_size for p in stale)


def step_prune(script, root, apply=False):
    """List (or, with --apply, delete) render-cache clips the current plan no longer uses. Only files inside render/
    are touched; the finished video, Shorts, narration, downloads and every reused clip stay. Run it when no render
    of this production is in progress."""
    stale, size = render_inventory(script, root)
    if not stale:
        print('Nothing to prune: every clip in render/ is used by the current plan.')
        return 0
    if not apply:
        print(f'{len(stale)} stale clips, {size / 1e9:.2f} GB, in {root / "render"} (dry run; add --apply to delete):')
        for path in stale[:10]:
            print(f'  {path.name}')
        if len(stale) > 10:
            print(f'  ... and {len(stale) - 10} more')
        return size
    for path in stale:
        path.unlink()
    print(f'Deleted {len(stale)} stale clips, freed {size / 1e9:.2f} GB.')
    return size


def step_usage(script, root):
    """usage_report.json and usage_report.md: machine time per step and storage per part of the production."""
    import usage
    timeline = json.loads((root / 'timeline.json').read_text())
    log_path = root / 'production_log.json'
    log = json.loads(log_path.read_text()) if log_path.exists() else []
    try:
        _, stale_bytes = render_inventory(script, root)
    except ProductionError:
        stale_bytes = 0
    report = usage.build_report(script['slug'], timeline['total'], log, usage.storage(root), stale_bytes)
    save_json(root / 'usage_report.json', report)
    (root / 'usage_report.md').write_text(usage.render_markdown(report))
    print(f"Usage: {report['compute']['longest_runs_seconds'] / 60:.1f} min of machine time (longest runs), "
          f"{report['storage_bytes']['total'] / 1e9:.1f} GB on disk ({stale_bytes / 1e9:.1f} GB stale render cache) "
          f"-> {root / 'usage_report.md'}")
    return report


if __name__ == '__main__':
    main()

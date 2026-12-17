"""Automated quality assurance for a finished production (CLAUDE.md sections 22 and 23).

    studio.py scripts/<slug>.json qa

Checks what a machine can check, writes qa/qa_report.md (+ .json) and contact sheets of real rendered
frames, and decides one of three statuses:
  BLOCKED                    a critical failure (missing subtitles, unresolved shot, licence needing review,
                             unverified claim, wrong format...). Never publish.
  NEEDS WORK                 no blocker, but the scorecard is under 85/100.
  READY FOR HUMAN REVIEW     every automated gate passed. A person still watches it and approves it;
                             automated checks do not replace editorial review.

Subjective scorecard rows (storytelling, relevance, packaging) come from the script's "editorial_review"
and are labelled as such: they are an assessment, not a prediction of YouTube performance.
"""
from __future__ import annotations

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

import lifecycle
import manifests
import settings

LUFS_TARGET, LUFS_TOLERANCE, TRUE_PEAK_MAX = -14.0, 1.0, -1.0
CAPTION_BAND = (900, 1076)            # rows where the long-form subtitles sit (MarginV 30 at 1080p)
SHORT_RANGE = (35.0, 60.0)
RUBRIC = [  # (key, label, maximum) as in CLAUDE.md section 23
    ('research', 'Historical accuracy and research', 15),
    ('story', 'Storytelling and script quality', 15),
    ('retention', 'Audience retention design', 15),
    ('cinematic', 'Cinematic visual quality', 15),
    ('relevance', 'Visual relevance and human storytelling', 10),
    ('sound', 'Narration and sound design', 10),
    ('subtitles', 'Subtitle quality', 5),
    ('packaging', 'Title and thumbnail', 10),
    ('package', 'Publishing package completeness', 5),
]


# ---------------------------------------------------------------- media probes

def probe(path: Path) -> dict:
    out = subprocess.run([settings.get().ffprobe, '-v', 'error', '-print_format', 'json', '-show_streams', '-show_format', str(path)],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    data = json.loads(out)
    video = next(s for s in data['streams'] if s['codec_type'] == 'video')
    audio = next((s for s in data['streams'] if s['codec_type'] == 'audio'), None)
    num, den = (int(x) for x in video['r_frame_rate'].split('/'))
    return dict(width=video['width'], height=video['height'], fps=num / den, vcodec=video['codec_name'],
                tag=video.get('codec_tag_string'), pix_fmt=video.get('pix_fmt'), duration=float(data['format']['duration']),
                video_duration=float(video.get('duration') or data['format']['duration']),
                acodec=audio['codec_name'] if audio else None, sample_rate=int(audio['sample_rate']) if audio else None)


def loudness(path: Path) -> dict:
    """Integrated loudness (LUFS) and true peak (dBTP) of the whole file, via ffmpeg's EBU R128 meter."""
    err = lifecycle.run([settings.get().ffmpeg, '-hide_banner', '-nostats', '-i', str(path), '-map', '0:a:0',
                          '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                        timeout=settings.ffmpeg_timeout(3600), what='measuring loudness', capture=True).stderr.decode()
    summary = err[err.rfind('Summary:'):]
    lufs = re.search(r'I:\s+(-?[\d.]+) LUFS', summary)
    peak = re.search(r'True peak:\s+Peak:\s+(-?[\d.]+|-inf) dBFS', summary)
    return dict(lufs=float(lufs.group(1)) if lufs else None,
                true_peak=float(peak.group(1)) if peak and peak.group(1) != '-inf' else None)


def grab(path: Path, t: float, size: tuple[int, int] | None = None) -> Image.Image:
    """One decoded frame at time t (fast seek)."""
    w, h = size or (0, 0)
    threads = str(max(1, settings.resources().encoder_threads))
    cmd = [settings.get().ffmpeg, '-v', 'error', '-threads', threads,
           '-filter_threads', threads, '-ss', f'{max(t, 0):.3f}', '-i', str(path), '-frames:v', '1']
    if size:
        cmd += ['-vf', f'scale={w}:{h}']
    raw = lifecycle.run(cmd + ['-f', 'image2pipe', '-vcodec', 'png', '-threads', '1', '-'],
                        timeout=60, what='grabbing QA frame', capture=True).stdout
    from io import BytesIO
    return Image.open(BytesIO(raw)).convert('RGB')


# ---------------------------------------------------------------- frame tests

def letterbox_sides(img: Image.Image, strip: int = 6) -> list[str]:
    """Sides that are flat black bars (not merely dark): near-zero and uniform while the picture has content."""
    a = np.asarray(img.convert('L'), dtype=np.float32)
    h, w = a.shape
    centre = a[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    if centre.mean() < 18:                       # a dark frame (fade, night shot): bars can't be judged
        return []
    sides = {'top': a[:strip], 'bottom': a[-strip:], 'left': a[:, :strip], 'right': a[:, -strip:]}
    return [k for k, v in sides.items() if np.percentile(v, 99) < 8 and v.std() < 2.0]


PACE_TARGET = 7.5        # seconds between meaningful visual changes (CLAUDE.md: about every 4-7 s)


def bar_depth(img: Image.Image, side: str, limit: int = 12) -> int:
    """How many rows (or columns) in from one edge stay completely dark."""
    a = np.asarray(img.convert('L'), dtype=np.float32)
    lines = {'top': a.max(axis=1), 'bottom': a.max(axis=1)[::-1], 'left': a.max(axis=0), 'right': a.max(axis=0)[::-1]}[side]
    lit = np.nonzero(lines > limit)[0]
    return int(lit[0]) if lit.size else len(lines)


def straight_edge(img: Image.Image, side: str, depth: int, limit: int = 12) -> bool:
    """A real bar ends in a straight line: the picture starts across (nearly) the whole width at once.
    A dark sky ends raggedly, where a few flames or rooftops first reach up into it."""
    a = np.asarray(img.convert('L'), dtype=np.float32)
    h, w = a.shape
    band = {'top': a[depth:depth + 4], 'bottom': a[h - depth - 4:h - depth],
            'left': a[:, depth:depth + 4], 'right': a[:, w - depth - 4:w - depth]}[side]
    return band.size > 0 and float((band > limit).mean()) > 0.6


def steady_bars(first: Image.Image, second: Image.Image, sides: list[str], tolerance: int = 3) -> list[str]:
    """Bars baked into footage keep the same straight edge from frame to frame; a night sky's dark band
    moves and has a ragged edge."""
    return [side for side in sides if abs(bar_depth(first, side) - bar_depth(second, side)) <= tolerance
            and straight_edge(first, side, bar_depth(first, side))]


def empty_picture(img: Image.Image) -> bool:
    """Nothing to look at: black, or a graphic's dark background still waiting for its first element.
    Real pictures, night scenes included, have bright detail (99th percentile above ~90, over 1% of pixels
    above 60); empty frames measured on the Nokia render stayed under 33 and 0.1%."""
    a = np.asarray(img.convert('L'), dtype=np.float32)
    return float(np.percentile(a, 99)) < 48 and float((a > 60).mean()) < 0.002


def caption_ink(final: Image.Image, clean: Image.Image, band: tuple[int, int] = CAPTION_BAND) -> float:
    """Share of caption-band pixels that changed strongly between the clean picture and the final video:
    burned-in text (white fill, black outline) changes many pixels a lot; re-encoding noise changes few."""
    a = np.asarray(final.convert('L'), dtype=np.int16)[band[0]:band[1]]
    b = np.asarray(clean.convert('L'), dtype=np.int16)[band[0]:band[1]]
    return float((np.abs(a - b) > 60).mean())


def dhash(img: Image.Image, size: int = 12) -> int:
    small = np.asarray(img.convert('L').resize((size + 1, size)), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int(''.join('1' if b else '0' for b in bits), 2)


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count('1')


def contact_sheets(frames: list[tuple[float, Image.Image, str]], folder: Path, per_sheet: int = 24) -> list[Path]:
    path, index = settings.font_file('ui_bold')
    font = ImageFont.truetype(path, 16, index=index)
    tw, th, cols = 384, 216, 4
    paths = []
    for page in range(0, len(frames), per_sheet):
        chunk = frames[page:page + per_sheet]
        rows = (len(chunk) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * tw, rows * (th + 24)), (20, 20, 20))
        d = ImageDraw.Draw(sheet)
        for n, (t, img, label) in enumerate(chunk):
            x, y = n % cols * tw, n // cols * (th + 24)
            sheet.paste(ImageOps.fit(img, (tw - 4, th - 4)), (x + 2, y + 2))
            d.text((x + 6, y + th + 2), f'{int(t // 60)}:{int(t % 60):02d}  {label}', font=font, fill=(235, 200, 120))
        path = folder / f'frames_{page // per_sheet + 1:02d}.jpg'
        sheet.save(path, quality=85)
        paths.append(path)
    return paths


# ---------------------------------------------------------------- package checks

def chapter_problems(starts: list[float], total: float) -> list[str]:
    """YouTube's chapter rules: first at 0:00, at least three, each at least 10 seconds, in order."""
    problems = []
    if not starts or starts[0] != 0:
        problems.append('first chapter must start at 0:00')
    if len(starts) < 3:
        problems.append('YouTube needs at least three chapters')
    ends = starts[1:] + [total]
    for n, (a, b) in enumerate(zip(starts, ends), 1):
        if b - a < 10:
            problems.append(f'chapter {n} is shorter than 10 seconds')
    if starts != sorted(starts):
        problems.append('chapters are out of order')
    return problems


def shot_stats(shots: list[dict]) -> dict:
    lengths = [s['end'] - s['start'] for s in shots]
    return dict(count=len(shots), mean=float(np.mean(lengths)), longest=float(max(lengths)),
                over_12s=sum(l > 12 for l in lengths), graphics=sum(bool(s['visual'].get('graphic')) for s in shots))


# ---------------------------------------------------------------- the report

def pacing(events: list[float], total: float) -> dict:
    """Intervals between visual changes: the mean, and the longest hold (where it starts)."""
    marks = sorted(e for e in events if 0 <= e < total) + [total]
    gaps = [(b - a, a) for a, b in zip(marks, marks[1:])]
    longest, at = max(gaps) if gaps else (total, 0.0)
    return dict(changes=len(marks) - 1, mean=round(float(np.mean([g for g, _ in gaps])), 2) if gaps else total,
                longest=round(longest, 2), longest_at=round(at, 2), over_12s=sum(g > 12 for g, _ in gaps))


def run(script: dict, root: Path, shots: list[dict], chapter_starts: list[float],
        events: list[float] | None = None) -> dict:
    qa_dir = root / 'qa'
    qa_dir.mkdir(exist_ok=True)
    blockers, warnings, passed, measured = [], [], [], {}
    final = root / f"{script['slug']}.mp4"
    clean = root / 'render' / 'visuals.mp4'          # the picture before subtitles were burned in
    timeline = json.loads((root / 'timeline.json').read_text())
    picks = json.loads((root / 'visuals/picks.json').read_text())

    # -- unresolved shots and placeholders
    missing = [s['index'] + 1 for s in shots if str(s['index']) not in picks]
    todo = re.findall(r'TODO[:\w]*', json.dumps(script))
    (blockers if missing else passed).append(f'unresolved shots: {missing}' if missing else 'every shot has a visual')
    if todo:
        blockers.append(f'placeholders left in the script: {sorted(set(todo))}')

    # -- licences and attribution
    rows = manifests.attribution_manifest(picks, shots)
    review = [r for r in rows if r['licence_status'] == 'review']
    if review:
        blockers.append('licences needing human review: ' + '; '.join(f"shot {r['shot']} {r['license']!r}" for r in review))
    else:
        passed.append(f'{len(rows)} outside assets match legacy attribution patterns; commercial permission is checked separately')
    no_source = [r['shot'] for r in rows if not r['source_url']]
    if no_source:
        blockers.append(f'assets without a source URL: shots {no_source}')
    if not (root / 'attribution.json').exists():
        warnings.append('attribution.json not written yet (run the kit step)')

    # -- research manifest
    claims = script.get('research', [])
    research_issues = manifests.research_problems(claims) if claims else ['no research manifest in the script']
    unverified = [c for c in claims if c.get('status') == 'unverified']
    no_url = [c['claim'][:50] for c in claims if not any(s.get('url') for s in c.get('sources', []))]
    if not claims or unverified:
        blockers.append('research: ' + ('; '.join(research_issues[:5])))
    elif research_issues:
        warnings += [f'research: {p}' for p in research_issues]
    else:
        passed.append(f'{len(claims)} material claims documented with sources and statuses')
    if no_url:
        warnings.append(f'{len(no_url)} claims cite a publication without a URL: {no_url[:4]}')

    # -- the long-form video
    if not final.exists():
        blockers.append(f'final video missing: {final.name} (run render)')
        info = None
    else:
        info = probe(final)
        measured['video'] = info
        # H.264 or HEVC (YouTube accepts both); HEVC must carry the hvc1 tag so Apple devices and QuickTime play it
        codec_ok = info['vcodec'] == 'h264' or (info['vcodec'] == 'hevc' and info.get('tag') == 'hvc1')
        fmt = (info['width'] == 1920 and info['height'] == 1080 and abs(info['fps'] - 30) < 0.01 and codec_ok
               and info.get('pix_fmt') == 'yuv420p')
        (passed if fmt else blockers).append(
            f"format {info['width']}x{info['height']} {info['fps']:.2f} fps {info['vcodec']}"
            f"{'/' + info['tag'] if info['vcodec'] == 'hevc' else ''} {info.get('pix_fmt')}/{info['acodec']}")
        drift = abs(info['duration'] - timeline['total'])
        (passed if drift < 0.5 else blockers).append(f"duration {info['duration']:.1f} s vs timeline {timeline['total']:.1f} s")
        # the container takes the soundtrack's length, so a picture that stops early (and therefore runs
        # ahead of the narration) only shows up in the video stream's own duration
        picture = info['video_duration']
        (passed if abs(picture - timeline['total']) < 0.5 else blockers).append(
            f"picture {picture:.1f} s vs narration {timeline['total']:.1f} s"
            + ('' if abs(picture - timeline['total']) < 0.5 else ': the picture is out of step with the voice'))
        minutes = info['duration'] / 60
        if not 12 <= minutes <= 20.5:
            warnings.append(f'running time {minutes:.1f} min is outside the 12-20 minute target')
        loud = loudness(final)
        measured['loudness'] = loud
        ok_l = loud['lufs'] is not None and abs(loud['lufs'] - LUFS_TARGET) <= LUFS_TOLERANCE
        ok_p = loud['true_peak'] is not None and loud['true_peak'] <= TRUE_PEAK_MAX + 0.3
        (passed if ok_l else blockers).append(f"loudness {loud['lufs']} LUFS (target {LUFS_TARGET} ± {LUFS_TOLERANCE})")
        (passed if ok_p else warnings).append(f"true peak {loud['true_peak']} dBTP (limit {TRUE_PEAK_MAX})")

    # -- frames: one per shot, from the final video and from the subtitle-free picture
    frame_rows = []
    if info and clean.exists():
        cues = manifests.parse_srt((root / 'captions.srt').read_text())

        def cue_at(t):
            return next((c for c in cues if c[0] + 0.15 <= t <= c[1] - 0.15), None)

        def sample(shot):
            mid = (shot['start'] + shot['end']) / 2
            cue = cue_at(mid)
            if cue is None:                                  # prefer a moment with a caption on screen
                inside = [c for c in cues if c[0] >= shot['start'] and c[1] <= shot['end']]
                if inside:
                    mid = (inside[0][0] + inside[0][1]) / 2
                    cue = inside[0]
            img, ref = grab(final, mid), grab(clean, mid)
            # picture checks use the subtitle-free frame: burned-in text would hide an empty or barred picture
            bars = letterbox_sides(ref)
            if bars:                                         # confirm against a second moment of the shot
                other = shot['start'] + 0.75 * (shot['end'] - shot['start'])
                bars = steady_bars(ref, grab(clean, other if abs(other - mid) > 0.5 else shot['start'] + 0.3), bars)
            return dict(shot=shot['index'] + 1, t=mid, img=img, has_cue=cue is not None,
                        ink=caption_ink(img, ref), bars=bars, hash=dhash(ref), blank=empty_picture(ref),
                        reuse=bool(shot.get('visual', {}).get('reuse')), graphic=bool(shot.get('visual', {}).get('graphic')))
        with ThreadPoolExecutor(max_workers=settings.resources().qa_workers) as pool:   # ffmpeg frame grabs
            frame_rows = list(pool.map(sample, shots))
        with_cue = [r for r in frame_rows if r['has_cue']]
        shown = [r for r in with_cue if r['ink'] > 0.004]
        rate = len(shown) / max(len(with_cue), 1)
        measured['subtitles'] = dict(sampled=len(with_cue), visible=len(shown), rate=round(rate, 3))
        (passed if rate >= 0.95 else blockers).append(
            f'burned-in subtitles visible in {len(shown)}/{len(with_cue)} sampled frames with an active cue')
        missing_caps = [r['shot'] for r in with_cue if r['ink'] <= 0.004]
        if missing_caps and rate >= 0.95:
            warnings.append(f'no caption detected at shots {missing_caps} (check those frames)')
        bars = [(r['shot'], r['bars']) for r in frame_rows if r['bars']]
        (warnings if bars else passed).append(f'black bars at shots {bars}' if bars else 'no letterbox or pillarbox bars in sampled frames')
        blank = [r['shot'] for r in frame_rows if r['blank']]
        (warnings if blank else passed).append(
            f'empty picture mid-shot (black, or a graphic not yet showing anything) at shots {blank}' if blank
            else 'every sampled frame shows a picture')
        dupes = []
        for i, a in enumerate(frame_rows):
            for b in frame_rows[i + 2:]:
                # repeated footage means outside pictures: each original graphic is drawn from its own spec, and
                # dark cards with a line of text all hash alike; a "reuse" callback is deliberate
                if a['graphic'] or b['graphic'] or b['reuse'] or a['blank'] or b['blank']:
                    continue
                if hamming(a['hash'], b['hash']) <= 6:
                    dupes.append((a['shot'], b['shot']))
        (warnings if dupes else passed).append(
            f'near-identical frames (possible repeated footage): {dupes}' if dupes else 'no repeated footage between shots')
        sheets = contact_sheets([(r['t'], r['img'], f"shot {r['shot']}" + (' NO CAPTION' if r['has_cue'] and r['ink'] <= 0.004 else ''))
                                 for r in frame_rows], qa_dir)
        measured['contact_sheets'] = [str(p.relative_to(root)) for p in sheets]
    elif info:
        blockers.append('render/visuals.mp4 missing: cannot verify burned-in subtitles (run render)')

    # -- shot pacing
    stats = shot_stats(shots)
    measured['shots'] = stats
    (passed if 3.5 <= stats['mean'] <= 9 else warnings).append(
        f"{stats['count']} shots, mean {stats['mean']:.1f} s, longest {stats['longest']:.1f} s, {stats['graphics']} original graphics")
    if stats['over_12s']:
        warnings.append(f"{stats['over_12s']} shots hold longer than 12 s")
    pace_stats = pacing(events, timeline['total']) if events else None
    if pace_stats:
        measured['pacing'] = pace_stats
        at = pace_stats['longest_at']
        (passed if pace_stats['mean'] <= PACE_TARGET and pace_stats['longest'] <= 14 else warnings).append(
            f"a visual change every {pace_stats['mean']:.1f} s on average (cuts, cards and graphic reveals; "
            f"target {PACE_TARGET:.1f} s or less); longest hold {pace_stats['longest']:.1f} s at {int(at // 60)}:{int(at % 60):02d}")

    # -- chapters and package
    problems = chapter_problems([round(t) for t in chapter_starts], timeline['total'])
    (blockers if problems else passed).append('chapters: ' + ('; '.join(problems) if problems else f'{len(chapter_starts)} valid chapters'))
    package = {
        'upload kit': (root / 'youtube_upload.md').exists(),
        '10 title candidates': len(script.get('title_candidates', [])) >= 10,
        '3 recommended titles': len(script.get('titles', [])) >= 3,
        '3 thumbnail concepts': len(script.get('thumbnail_concepts', [])) >= 3,
        '3 thumbnail images': len(list((root / 'thumbnails').glob('*.jpg'))) >= 3 if (root / 'thumbnails').is_dir() else False,
        'pinned comment': bool(script.get('pinned_comment')),
        'community post': bool(script.get('community_post')),
        'end screen / related video': bool(script.get('end_screen')),
        'playlist': bool(script.get('playlist')),
        'AI disclosure': bool(script.get('disclosure')),
        'research references': (root / 'fact_check.md').exists(),
        'attribution manifest': (root / 'attribution.json').exists(),
        'SRT and VTT subtitles': (root / 'captions.srt').exists() and (root / 'captions.vtt').exists(),
        'publishing schedule': (root / 'publishing_schedule.md').exists(),
    }
    description = root / 'description.txt'
    if description.exists():                  # YouTube refuses longer descriptions, so the upload would fail
        size = len(description.read_text().encode())
        measured['description_bytes'] = size
        (blockers if size > 5000 else passed).append(f'description {size} of 5000 bytes')
    package['description.txt'] = description.exists()
    measured['package'] = package
    absent = [k for k, v in package.items() if not v]
    (warnings if absent else passed).append(f'publishing package missing: {absent}' if absent else 'publishing package complete')

    # -- Shorts
    shorts = []
    short_dir = root / 'shorts'
    for spec in script.get('shorts', []):
        path = next(iter(sorted(short_dir.glob(f"*{spec['slug']}.mp4"))), None) if short_dir.is_dir() else None
        if not path:
            warnings.append(f"Short not rendered: {spec['slug']}")
            continue
        s = probe(path)
        l = loudness(path)
        row = dict(slug=spec['slug'], seconds=round(s['duration'], 1), size=f"{s['width']}x{s['height']}",
                   lufs=l['lufs'], cta=bool(spec.get('cta')))
        shorts.append(row)
        if (s['width'], s['height']) != (1080, 1920):
            blockers.append(f"Short {spec['slug']} is {row['size']}, not 1080x1920")
        if s['video_duration'] < s['duration'] - 0.5:
            blockers.append(f"Short {spec['slug']} picture stops at {s['video_duration']:.1f} s of {row['seconds']} s")
        if s['duration'] > 60:
            blockers.append(f"Short {spec['slug']} runs {row['seconds']} s (over 60)")
        elif s['duration'] < SHORT_RANGE[0]:
            warnings.append(f"Short {spec['slug']} runs {row['seconds']} s (under {SHORT_RANGE[0]:.0f})")
        if l['lufs'] is None or abs(l['lufs'] - LUFS_TARGET) > 1.5:
            warnings.append(f"Short {spec['slug']} loudness {l['lufs']} LUFS")
    measured['shorts'] = shorts
    if shorts:
        n = len(shorts)
        (passed if 4 <= n <= 5 else warnings).append(f'{n} Shorts rendered (target 4-5)')

    # -- scorecard
    editorial = script.get('editorial_review', {})
    score = {}
    verified = sum(c.get('status') in ('verified', 'qualified', 'disputed') for c in claims)
    score['research'] = round(15 * verified / max(len(claims), 1) - (2 if no_url else 0), 1) if claims else 0
    score['story'] = editorial.get('story', {}).get('score', 0)
    mean_change = pace_stats['mean'] if pace_stats else stats['mean']     # shot length when events are unknown
    pace = 1.0 if 3.5 <= mean_change <= PACE_TARGET else 0.7
    score['retention'] = round(min(15, editorial.get('retention', {}).get('score', 0)) * pace, 1)
    cine = 15
    if info is None or not (info['width'] == 1920 and info['height'] == 1080):
        cine = 0
    cine -= 2 * bool(frame_rows and any(r['bars'] for r in frame_rows))
    cine -= 1 * bool(frame_rows and any(r['blank'] for r in frame_rows))
    cine = min(cine, editorial.get('cinematic', {}).get('score', cine))
    score['cinematic'] = max(cine, 0)
    score['relevance'] = editorial.get('relevance', {}).get('score', 0)
    loud = measured.get('loudness', {})
    sound = 10 if loud.get('lufs') is not None and abs(loud['lufs'] - LUFS_TARGET) <= LUFS_TOLERANCE else 4
    score['sound'] = min(sound, editorial.get('sound', {}).get('score', sound))
    rate = measured.get('subtitles', {}).get('rate', 0)
    score['subtitles'] = 5 if rate >= 0.95 else round(5 * rate, 1)
    score['packaging'] = editorial.get('packaging', {}).get('score', 0)
    score['package'] = round(5 * sum(package.values()) / len(package), 1)
    total = round(sum(score.values()), 1)
    from compliance.reports import build as build_compliance
    compliance=build_compliance(script,root,shots=shots)
    if compliance['status']=='BLOCKED':
        blockers.extend('compliance: '+message for message in compliance['unresolved_compliance_concerns'])
    status = 'BLOCKED' if blockers else ('NEEDS WORK' if total < 85 else 'READY FOR HUMAN REVIEW')
    report = dict(status=status, total=total, score=score, blockers=blockers, warnings=warnings, passed=passed,
                  measured={k: v for k, v in measured.items()}, editorial_notes={k: v.get('note', '') for k, v in editorial.items()})
    (qa_dir / 'qa_report.json').write_text(json.dumps(report, indent=2, default=str))
    (qa_dir / 'qa_report.md').write_text(render_markdown(script, report))
    return report


def render_markdown(script: dict, report: dict) -> str:
    lines = [f"# Quality assurance report: {script['title']}", '',
             f"**Status: {report['status']}**  ·  editorial score **{report['total']}/100** (target 85)", '',
             'Automated checks cannot replace a human watching the film. Final approval before publishing is required.', '',
             '## Scorecard', '', '| Category | Score | Max | Basis |', '|---|---:|---:|---|']
    automated = {'research': 'research manifest statuses', 'subtitles': 'measured in rendered frames',
                 'package': 'package checklist', 'cinematic': 'measured format and frames, capped by editorial review',
                 'sound': 'measured loudness, capped by editorial review', 'retention': 'editorial review x measured visual-change pacing'}
    for key, label, cap in RUBRIC:
        basis = automated.get(key, 'editorial review (subjective)')
        lines.append(f"| {label} | {report['score'][key]} | {cap} | {basis} |")
    lines += ['', f"Total: **{report['total']}/100**. These are editorial assessments, not predictions of YouTube performance.", '']
    for title, key in (('Blockers (must fix before publishing)', 'blockers'), ('Warnings', 'warnings'), ('Passed', 'passed')):
        lines += [f'## {title}', *([f'- {x}' for x in report[key]] or ['- None.']), '']
    notes = {k: v for k, v in report['editorial_notes'].items() if v}
    if notes:
        lines += ['## Editorial review notes', *[f'- **{k}**: {v}' for k, v in notes.items()], '']
    m = report['measured']
    if m.get('contact_sheets'):
        lines += ['## Frame contact sheets', *[f'- `{p}`' for p in m['contact_sheets']], '']
    if m.get('shorts'):
        lines += ['## Shorts', '| Short | Seconds | Size | LUFS | CTA |', '|---|---:|---|---:|---|',
                  *[f"| {s['slug']} | {s['seconds']} | {s['size']} | {s['lufs']} | {'yes' if s['cta'] else 'default'} |"
                    for s in m['shorts']], '']
    return '\n'.join(lines)

"""Tests for the production manifests, the QA checks and the new visual tools (crop, portrait, reuse).

All deterministic and offline: no provider APIs are called. The ffmpeg-based test generates its own
tiny clip and is skipped when ffmpeg is not installed.
"""
import json
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw

import graphics
import manifests
import qa
import studio


# ---------------------------------------------------------------- licences and attribution

@pytest.mark.parametrize('licence, status', [
    ('Public domain', 'ok'), ('CC0', 'ok'), ('Pixabay Content License', 'ok'), ('PDM', 'ok'),
    ('CC BY 4.0', 'attribution'), ('CC BY 2.0', 'attribution'), ('CC BY 3.0 de', 'attribution'), ('by', 'attribution'),
    ('CC BY-SA 3.0', 'review'), ('CC BY-NC 2.0', 'review'), ('CC BY-ND 4.0', 'review'), ('All rights reserved', 'review'),
    ('', 'review'),
])
def test_licence_status_allows_only_commercial_licences_without_share_alike(licence, status):
    assert manifests.licence_status(licence) == status


def _shot(i, start, end, visual=None):
    return dict(index=i, start=start, end=end, text=f'line {i}', visual=visual or {}, beats=[i])


def test_attribution_manifest_lists_outside_assets_with_changes_and_credits(tmp_path):
    photo = tmp_path / 'a.jpg'
    Image.new('RGB', (10, 10)).save(photo)
    picks = {
        '0': dict(id='commons-1#cropab', provider='Wikimedia', kind='image', title='File:Leo Mechelin 1900.jpg',
                  source='https://commons.wikimedia.org/wiki/File:Leo_Mechelin_1900.jpg', artist='Atelier Apollo',
                  license='CC BY 2.0', license_url='https://creativecommons.org/licenses/by/2.0', local_path=str(photo),
                  crop=[0.1, 0.1, 0.9, 0.5]),
        '1': dict(id='pixabay-True-5', provider='Pixabay', kind='video', title='city', source='https://pixabay.com/x',
                  artist='u', license='Pixabay Content License', license_url='', local_path=str(photo)),
        '2': dict(id='graphic-x', provider='Graphic', kind='graphic', title='date graphic', source='', artist='Gilded Echo',
                  license='original', license_url='', local_path=str(photo)),
    }
    shots = [_shot(0, 0, 5, {'motion': 'zoom_in'}), _shot(1, 5, 9), _shot(2, 9, 12)]
    rows = manifests.attribution_manifest(picks, shots)
    assert [r['shot'] for r in rows] == [1, 2]                     # the original graphic needs no attribution
    first = rows[0]
    assert first['licence_status'] == 'attribution'
    assert 'cropped' in first['modifications'] and '(cropped)' in first['required_attribution']
    assert first['scene'] == '0:00-0:05' and first['downloaded'] is None  # legacy cache has no real retrieval receipt
    assert rows[1]['required_attribution'] == '' and 'trimmed' in rows[1]['modifications']
    js, cs = manifests.write_attribution(rows, tmp_path)
    assert json.loads(js.read_text())[0]['asset_id'] == 'commons-1#cropab'
    assert cs.read_text().splitlines()[0].startswith('asset_id,shot,scene')


def test_credit_lines_say_when_a_cc_by_photo_was_cropped():
    picks = {'0': dict(license='CC BY 4.0', source='https://x/1', title='File:Kari-Kairamo-1976.jpg', artist='Kuvasiskot',
                       crop=[0, 0.2, 1, 0.6]),
             '1': dict(license='Public domain', source='https://x/2', title='File:p.jpg', artist='')}
    lines = studio.credit_lines(picks, picks)
    assert lines == ['CC BY 4.0:', '- Kari-Kairamo-1976 (cropped), Kuvasiskot: https://x/1']


def test_credit_lines_group_by_licence_and_use_short_commons_links():
    commons = 'https://commons.wikimedia.org/wiki/File:'
    picks = {'0': dict(license='CC BY 2.0', source=commons + 'A.jpg', title='File:A.jpg', artist='Ann', pageid=11),
             '1': dict(license='CC BY 4.0', source=commons + 'B_-_panoramio.jpg', title='File:B - panoramio.jpg',
                       artist='Bo from Milan, Italia', pageid=22),           # Flickr's place suffix is dropped
             '2': dict(license='CC BY 2.0', source=commons + 'A.jpg', title='File:A.jpg', artist='Ann', pageid=11),
             '3': dict(license='CC BY 2.0', source=commons + 'C.jpg', title='File:' + 'Long title words ' * 5 + '.jpg',
                       artist='Cy')}
    assert studio.credit_lines(picks, picks) == [
        'CC BY 2.0:',
        '- A, Ann: https://commons.wikimedia.org/?curid=11',
        '- Long title words Long title words…, Cy: https://commons.wikimedia.org/wiki/File:C.jpg',
        'CC BY 4.0:',
        '- B, Bo: https://commons.wikimedia.org/?curid=22']


def test_backfill_pageids_batches_titles_and_maps_normalised_names():
    class Response:
        def __init__(self, data): self.data = data
        def raise_for_status(self): pass
        def json(self): return self.data

    class Session:
        def __init__(self): self.calls = []
        def get(self, url, params, timeout):
            titles = params['titles'].split('|')
            self.calls.append(titles)
            return Response({'query': {
                'normalized': [{'from': t, 'to': t.replace('file:', 'File:')} for t in titles if t.startswith('file:')],
                'pages': [{'title': t.replace('file:', 'File:'), 'pageid': 1000 + n} for n, t in enumerate(titles)]}})

    commons = 'https://commons.wikimedia.org/wiki/'
    picks = {str(n): dict(source=f'{commons}File:Photo_{n}%E2%80%933.jpg') for n in range(60)}
    picks['60'] = dict(source=commons + 'file:lower.jpg')
    picks['61'] = dict(source='https://pixabay.com/videos/id-1/')            # not Commons: left alone
    picks['62'] = dict(source=commons + 'File:Known.jpg', pageid=7)          # already known: not asked again
    session = Session()
    assert studio.backfill_pageids(picks, session, 'https://api') == 61
    assert [len(c) for c in session.calls] == [50, 11]
    assert session.calls[0][0] == 'File:Photo 0–3.jpg'                    # URL-decoded, underscores to spaces
    assert picks['0']['pageid'] == 1000 and picks['60']['pageid'] == 1010
    assert 'pageid' not in picks['61'] and picks['62']['pageid'] == 7


# ---------------------------------------------------------------- research and subtitles

def test_research_problems_flag_missing_sources_unverified_and_unexplained_doubt():
    claims = [dict(claim='a', sources=[{'name': 's', 'url': 'u'}], status='verified'),
              dict(claim='b', sources=[], status='verified'),
              dict(claim='c', sources=[{'name': 's'}], status='unverified'),
              dict(claim='d', sources=[{'name': 's'}], status='qualified'),
              dict(claim='e', sources=[{'name': 's'}], status='probably')]
    problems = manifests.research_problems(claims)
    assert any('no source' in p for p in problems)
    assert any('cannot be published' in p for p in problems)
    assert any('explain the uncertainty' in p for p in problems)
    assert any('status must be' in p for p in problems)
    assert not any("'a'" in p for p in problems)


def test_write_research_produces_a_readable_report(tmp_path):
    claims = [dict(claim='Nokia was founded in 1865.', beats=[10], status='verified', event_date='1865',
                   sources=[{'name': 'Nokia history', 'url': 'https://www.nokia.com/about-us/company/our-history/'}])]
    report = manifests.write_research(claims, tmp_path, 'T').read_text()
    assert 'Status: **verified** (beats 11)' in report and 'nokia.com' in report and '- None found.' in report
    assert json.loads((tmp_path / 'research_manifest.json').read_text()) == claims


def test_srt_converts_to_vtt_and_parses():
    srt = '1\n00:00:01,000 --> 00:00:02,500\nHello there.\n\n2\n00:01:02,040 --> 00:01:03,000\nSecond\nline\n'
    vtt = manifests.srt_to_vtt(srt)
    assert vtt.startswith('WEBVTT\n\n00:00:01.000 --> 00:00:02.500\nHello there.')
    assert '00:01:02.040 --> 00:01:03.000\nSecond\nline' in vtt
    assert manifests.parse_srt(srt) == [(1.0, 2.5, 'Hello there.'), (62.04, 63.0, 'Second line')]


# ---------------------------------------------------------------- visual tools

def test_crop_still_cuts_from_the_full_resolution_download_and_caches(tmp_path):
    poster, raw = tmp_path / 'x.jpg', tmp_path / 'x.raw'
    Image.new('RGB', (800, 400), 'white').save(poster, 'JPEG')
    big = Image.new('RGB', (2000, 1000), 'white')
    ImageDraw.Draw(big).rectangle([1000, 0, 2000, 1000], fill='red')
    big.save(raw, 'PNG')
    out = studio.crop_still(poster, [0.5, 0.0, 1.0, 1.0])
    with Image.open(out) as im:
        assert im.size == (1000, 1000)                    # from the raw file, not the small poster
        assert im.getpixel((500, 500))[0] > 200 and im.getpixel((500, 500))[1] < 60
    assert studio.crop_still(poster, [0.5, 0.0, 1.0, 1.0]) == out
    with pytest.raises(ValueError):
        studio.crop_still(poster, [0.6, 0.0, 0.5, 1.0])
    with pytest.raises(ValueError):
        studio.crop_still(poster, [0.0, 0.0, 0.1, 0.1])   # too small to show


def test_portrait_and_partly_synced_statement_draw_frames(tmp_path):
    photo = tmp_path / 'p.jpg'
    Image.new('RGB', (600, 800), (120, 90, 60)).save(photo)
    portrait = dict(type='portrait', photo=str(photo), name='JORMA OLLILA', role="Nokia's new chief executive",
                    kicker='1992', caption='Pictured in 1972')
    statement = dict(type='statement', lines=['JUNK', 'Fitch, S&P and Moody\'s'], big=0, times=[1.0])
    for spec in (portrait, dict(portrait, side='right'), statement):
        for t in (0.0, 1.5, 5.0):
            assert graphics.frame(spec, t, 5.0, graphics.dark_background()).size == (graphics.W, graphics.H)
    # the photo sits inside the picture and above the subtitle band
    img = np.asarray(graphics.frame(portrait, 5.0, 5.0, graphics.dark_background()))
    assert img[:, :, 0][int(graphics.H * 0.46), int(graphics.W * 0.29)] > 90
    assert img[1000:, int(graphics.W * 0.29)].mean() < 60


def test_rendered_clip_appears_only_when_complete(tmp_path, monkeypatch):
    seen = {}

    def fake_image(src, out, seconds, motion):
        seen['path'] = out
        out.write_bytes(b'x')
    monkeypatch.setattr(studio, 'render_image', fake_image)
    final = tmp_path / 'shot_0001.mp4'
    studio.render_shot(('src.jpg', final, 2.0, 'zoom_in', 'image'))
    assert seen['path'].name == 'shot_0001.part.mp4' and final.exists() and not seen['path'].exists()


# ---------------------------------------------------------------- QA frame checks

def test_letterbox_detection_finds_bars_but_not_dark_graphic_backgrounds():
    picture = np.full((1080, 1920, 3), 120, np.uint8)
    picture[:140] = 0
    picture[-140:] = 0
    assert sorted(qa.letterbox_sides(Image.fromarray(picture))) == ['bottom', 'top']
    full = np.random.default_rng(1).integers(40, 200, (1080, 1920, 3), dtype=np.uint8)
    assert qa.letterbox_sides(Image.fromarray(full)) == []
    graphic = graphics.frame(dict(type='date', text='1991', kicker='K'), 3, 4, graphics.dark_background())
    assert qa.letterbox_sides(Image.fromarray(graphics.finish(graphic, 0))) == []


def test_caption_ink_sees_burned_in_text_and_ignores_noise():
    rng = np.random.default_rng(2)
    clean = Image.fromarray(rng.integers(60, 120, (1080, 1920, 3), dtype=np.uint8))
    noisy = Image.fromarray(np.clip(np.asarray(clean, np.int16) + rng.integers(-6, 7, (1080, 1920, 3)), 0, 255).astype(np.uint8))
    captioned = clean.copy()
    d = ImageDraw.Draw(captioned)
    font = graphics.font('heavy', 48)
    d.text((700, 990), 'Burned-in subtitle text', font=font, fill='white', stroke_width=3, stroke_fill='black')
    assert qa.caption_ink(noisy, clean) < 0.001
    assert qa.caption_ink(captioned, clean) > 0.004


def test_chapter_rules_and_duplicate_hashes():
    assert qa.chapter_problems([0, 60, 120], 300) == []
    problems = qa.chapter_problems([5, 9, 300], 305)
    assert any('0:00' in p for p in problems) and any('shorter than 10' in p for p in problems)
    assert any('at least three' in p for p in qa.chapter_problems([0, 100], 300))
    a = Image.fromarray(np.random.default_rng(3).integers(0, 255, (108, 192, 3), dtype=np.uint8))
    b = Image.fromarray(np.random.default_rng(4).integers(0, 255, (108, 192, 3), dtype=np.uint8))
    assert qa.hamming(qa.dhash(a), qa.dhash(a.copy())) == 0
    assert qa.hamming(qa.dhash(a), qa.dhash(b)) > 30


def test_publishing_schedule_lists_one_short_per_day():
    script = dict(title='T', titles=['Best title'], publish={'documentary': '2026-12-11 14:00 UTC', 'shorts_start': '2026-12-12',
                                                             'shorts_time': '14:00 UTC'},
                  shorts=[dict(title='S1'), dict(title='S2')], community_post='x')
    text = studio.publishing_schedule(script)
    assert '| 2026-12-11 14:00 UTC | Documentary: **Best title**' in text
    assert '| 2026-12-12 14:00 UTC | Short 1: S1' in text and '| 2026-12-13 14:00 UTC | Short 2: S2' in text


@pytest.mark.skipif(shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None, reason='needs ffmpeg')
def test_probe_loudness_and_grab_on_a_generated_clip(tmp_path):
    """Integration test with real ffmpeg (local only): a 3 s 1920x1080 clip with a tone."""
    clip = tmp_path / 'c.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=30:duration=3',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(clip)], check=True)
    info = qa.probe(clip)
    assert (info['width'], info['height'], round(info['fps'])) == (1920, 1080, 30) and info['vcodec'] == 'h264'
    loud = qa.loudness(clip)
    assert loud['lufs'] is not None and -24 < loud['lufs'] < -19   # ffmpeg's default sine: about -21.8 LUFS
    frame = qa.grab(clip, 1.5)
    assert frame.size == (1920, 1080) and qa.letterbox_sides(frame) == []


@pytest.mark.skipif(shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None, reason='needs ffmpeg')
def test_a_picture_shorter_than_its_soundtrack_is_caught(tmp_path):
    """Integration test with real ffmpeg (local only). Reproduces the Nokia render fault: a truncated clip ended
    the picture early while the full-length narration kept the container at the right duration."""
    clip = tmp_path / 'short_picture.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30:duration=1',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(clip)], check=True)
    info = qa.probe(clip)
    assert info['duration'] > 2.9 and info['video_duration'] < 1.1    # the container hides it; the stream does not
    assert 0.9 < studio.video_seconds(clip) < 1.1
    assert studio.clip_ready(clip, 1.0) and not studio.clip_ready(clip, 2.0)
    assert not studio.clip_ready(tmp_path / 'missing.mp4', 1.0) and studio.video_seconds(tmp_path / 'missing.mp4') == 0.0


# ---------------------------------------------------------------- graphics fixed after reviewing the Nokia frames

@pytest.mark.parametrize('claim_lines,note_lines', [(1, 0), (1, 1), (1, 2), (2, 1), (2, 2), (3, 1)])
def test_verdict_cards_stay_above_the_subtitles(claim_lines, note_lines):
    kicker, claims, stamp_top, notes = graphics.verdict_layout(claim_lines, note_lines)
    assert graphics.SAFE_TOP <= kicker < claims[0] < stamp_top
    lowest = notes[-1] if notes else stamp_top + 260
    assert lowest <= graphics.SAFE_BOTTOM                      # subtitles start below 0.80 H


def ink(layer, box):
    return int((np.asarray(layer.crop(box))[..., 3] > 40).sum())


def test_a_counter_never_shows_a_frozen_zero_before_its_cue():
    spec = dict(type='counter', to=5.44, decimals=2, prefix='€', suffix=' BILLION', kicker='3 SEPTEMBER 2013',
                label='Microsoft buys the phone business', times=[7.8])
    number_band = (0, int(graphics.H * 0.55) - 200, graphics.W, int(graphics.H * 0.55) + 10)
    early, landed = (Image.new('RGBA', (graphics.W, graphics.H)) for _ in range(2))
    graphics.draw_counter(early, spec, 2.0, 11.0)
    graphics.draw_counter(landed, spec, 8.5, 11.0)
    assert ink(early, number_band) == 0 and ink(landed, number_band) > 5000
    label_band = (0, int(graphics.H * 0.55) + 60, graphics.W, int(graphics.H * 0.55) + 200)
    assert ink(early, label_band) > 1000                       # the context is on screen while we wait


def test_uncued_bars_follow_the_last_cue_in_order():
    items = [dict(label=n, value=v, display=f'{v}%') for n, v in (('Huawei', 31), ('Nokia', 13), ('Ericsson', 12), ('ZTE', 10))]
    spec = dict(type='bars', title='Share', items=items, times=[0.25, 6.4])
    rows, _, _ = graphics.bars_layout(4, False)
    third = (300, int(rows[2]) - 40, 700, int(rows[2]) + 2)    # the label row of item 3
    before, after = (Image.new('RGBA', (graphics.W, graphics.H)) for _ in range(2))
    graphics.draw_bars(before, spec, 6.0, 13.8)
    graphics.draw_bars(after, spec, 8.0, 13.8)
    assert ink(before, third) == 0 and ink(after, third) > 200


def test_empty_picture_tells_dead_frames_from_dark_scenes():
    black = Image.new('L', (320, 180), 1)
    gradient = Image.fromarray((np.linspace(8, 30, 320)[None, :].repeat(180, 0)).astype(np.uint8))
    night = Image.new('L', (320, 180), 3)
    night.paste(220, (120, 120, 200, 175))                     # a fire in the dark: 7% of the frame
    assert qa.empty_picture(black) and qa.empty_picture(gradient) and not qa.empty_picture(night)


def test_bars_must_hold_their_edge_across_two_frames():
    def framed(depth):
        img = Image.new('L', (320, 180), 0)
        img.paste(150, (0, depth, 320, 180 - depth))
        return img
    assert qa.bar_depth(framed(20), 'top') == 20 and qa.bar_depth(framed(20), 'bottom') == 20
    assert qa.steady_bars(framed(20), framed(21), ['top', 'bottom']) == ['top', 'bottom']    # baked-in letterbox
    assert qa.steady_bars(framed(20), framed(45), ['top']) == []                            # a moving dark band
    sky = Image.new('L', (320, 180), 0)
    sky.paste(150, (140, 30, 180, 180))                         # a fire reaching up into a black night sky
    assert qa.steady_bars(sky, sky, ['top']) == []              # steady, but its edge is ragged: not a bar


@pytest.mark.parametrize('n,source', [(1, True), (2, True), (3, True), (4, True), (4, False), (5, True)])
def test_bars_and_their_source_line_fit_above_the_subtitles(n, source):
    rows, thick, source_y = graphics.bars_layout(n, source)
    last_bottom = rows[-1] + 22 + thick
    assert last_bottom <= graphics.SAFE_BOTTOM - 10
    if source:
        assert last_bottom <= source_y - 30 <= graphics.SAFE_BOTTOM
    assert all(b - a >= thick + 50 for a, b in zip(rows, rows[1:]))     # each label clears the bar above it


# ---------------------------------------------------------------- cuts inside a beat (pacing without re-voicing)

def cut_fixture(tmp_path, cuts, hold_next=False):
    """Two beats: beat 0 'one two three four five six seven eight' (1 s per word from 10 s), beat 1 after it."""
    (tmp_path / 'beats').mkdir()
    texts = ['one two three four five six seven eight.', 'nine ten.']
    for b, text in enumerate(texts):
        words = [dict(text=w, start=float(k), end=k + 0.8) for k, w in enumerate(text.split())]
        (tmp_path / 'beats' / f'beat_{b:04d}.json').write_text(json.dumps({'words': words}))
    script = {'chapters': [{'beats': [
        dict(text=texts[0], visual={'commons': ['File:A.jpg'], 'motion': 'fit', 'cuts': cuts}),
        dict(text=texts[1], visual={'commons': ['File:C.jpg']}, hold=hold_next)]}]}
    timeline = {'beats': [dict(index=0, start=10.0, end=18.2, speech_end=18.0),
                          dict(index=1, start=18.2, end=20.4, speech_end=20.0)], 'total': 20.4}
    return script, timeline


def test_cuts_split_a_beat_on_its_spoken_words(tmp_path):
    script, timeline = cut_fixture(tmp_path, [{'at': 'four', 'commons': ['File:B.jpg']},
                                              {'at': 'seven', 'graphic': {'type': 'title', 'text': 'X'}}])
    shots = studio.shots_of(script, timeline, tmp_path)
    assert [(round(s['start'], 2), round(s['end'], 2)) for s in shots] == [(0.0, 12.88), (12.88, 15.88), (15.88, 18.2), (18.2, 20.4)]
    assert [s['text'] for s in shots[:3]] == ['one two three', 'four five six', 'seven eight.']
    assert shots[0]['visual'] == {'commons': ['File:A.jpg'], 'motion': 'fit'}           # the cuts list is consumed
    assert shots[1]['visual'] == {'commons': ['File:B.jpg']} and shots[2]['visual']['graphic']['text'] == 'X'
    assert [studio.shot_label(s) for s in shots] == ['b0000', 'b0000b', 'b0000c', 'b0001']
    words = studio.shot_words(shots[1], timeline, tmp_path)          # only the words inside the cut shot
    assert [w['text'] for w in words] == ['four', 'five', 'six'] and abs(words[0]['start'] - 0.12) < 1e-6


def test_a_held_beat_extends_the_last_part_of_a_cut_beat(tmp_path):
    script, timeline = cut_fixture(tmp_path, [{'at': 'five', 'commons': ['File:B.jpg']}], hold_next=True)
    shots = studio.shots_of(script, timeline, tmp_path)
    assert len(shots) == 2 and shots[1]['end'] == 20.4 and shots[1]['beats'] == [0, 1]


def test_cut_errors_are_explicit(tmp_path):
    script, timeline = cut_fixture(tmp_path, [{'at': 'eleven', 'commons': ['File:B.jpg']}])
    with pytest.raises(ValueError, match='not spoken'):
        studio.shots_of(script, timeline, tmp_path)
    with pytest.raises(ValueError, match='needs root'):
        studio.shots_of(script, timeline)
    script['chapters'][0]['beats'][0]['visual']['cuts'] = [{'at': 'eight', 'commons': ['File:B.jpg']}]
    with pytest.raises(ValueError, match='minimum'):                 # 'eight' leaves a 1.3 s final shot
        studio.shots_of(script, timeline, tmp_path)


def test_pacing_reports_mean_interval_and_the_longest_hold():
    stats = qa.pacing([0, 4, 8, 20, 24], 30)
    assert stats['changes'] == 5 and stats['mean'] == 6.0
    assert (stats['longest'], stats['longest_at'], stats['over_12s']) == (12.0, 8.0, 0)


def test_visual_events_count_cuts_cards_and_graphic_reveals(tmp_path):
    script, timeline = cut_fixture(tmp_path, [{'at': 'four', 'graphic': {
        'type': 'statement', 'lines': ['A', 'B'], 'sync': ['five', 'six']}}])
    timeline['beats'][0]['card_start'] = 7.2
    shots = studio.shots_of(script, timeline, tmp_path)
    events = studio.visual_events(script, tmp_path, timeline, shots)
    # card 7.2; cuts at 0, 12.88 and 18.2; statement lines on 'five' (14.0) and 'six' (15.0); camera moves don't count
    assert events == [0.0, 7.2, 12.88, 14.0, 15.0, 18.2]

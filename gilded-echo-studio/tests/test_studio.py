import studio


def words(text, step=0.3):
    return [dict(text=w, start=i * step, end=i * step + 0.25) for i, w in enumerate(text.split())]


def test_display_words_attaches_punctuation_and_opening_quotes():
    raw = [dict(text=t, start=i, end=i + 0.5) for i, t in enumerate(['He', 'said', '“', 'Rome', '”', 'fell', '.'])]
    assert [w['text'] for w in studio.display_words(raw)] == ['He', 'said', '“Rome”', 'fell.']


def test_caption_cues_are_balanced_without_orphans():
    cues = studio.caption_cues(words('One two three four five six seven eight nine ten.'))
    sizes = [len(c['text'].split()) for c in cues]
    assert sizes == [5, 5]
    cues = studio.caption_cues(words('One two three four five six seven eight.'))
    assert all(len(c['text'].split()) > 1 for c in cues)


def test_caption_cues_break_at_sentences_and_never_overlap():
    cues = studio.caption_cues(words('Rome burned. The emperor fled north, and the city fell silent.'))
    assert cues[0]['text'] == 'Rome burned.'
    assert all(a['end'] <= b['start'] for a, b in zip(cues, cues[1:]))
    assert all(c['end'] - c['start'] >= 0.5 for c in cues)


def test_shots_hold_merges_beats_and_first_shot_starts_at_zero():
    script = {'chapters': [{'title': 'A', 'beats': [
        {'text': 'one', 'visual': {'query': 'x'}}, {'text': 'two', 'hold': True}, {'text': 'three'}]},
        {'title': 'B', 'beats': [{'text': 'four', 'hold': True}]}]}
    timeline = {'beats': [dict(index=i, chapter=c, start=1.0 + i, end=2.0 + i) for i, c in enumerate([0, 0, 0, 1])]}
    shots = studio.shots_of(script, timeline)
    assert [s['beats'] for s in shots] == [[0, 1], [2], [3]]   # hold never crosses a chapter
    assert shots[0]['start'] == 0.0 and shots[0]['end'] == 3.0


def test_motion_rects_stay_inside_the_image():
    for motion in ['zoom_in', 'zoom_out', 'pan_left', 'pan_right', 'tilt_down', 'tilt_up']:
        for size in [(2560, 1440), (1600, 2400), (3000, 1000)]:
            for x0, y0, x1, y1 in studio.motion_rects(*size, motion, 60):
                assert -1e-6 <= x0 < x1 <= size[0] + 1e-6 and -1e-6 <= y0 < y1 <= size[1] + 1e-6


def test_roman_numerals():
    assert [studio.roman(n) for n in (1, 4, 6, 9, 12)] == ['I', 'IV', 'VI', 'IX', 'XII']


def test_display_words_attach_currency_to_the_number():
    raw = [dict(text=t, start=i, end=i + 0.5) for i, t in enumerate(['for', '$', '700', 'billion', '.'])]
    assert [w['text'] for w in studio.display_words(raw)] == ['for', '$700', 'billion.']


def test_lexicon_marks_whole_words_once():
    text = studio.apply_lexicon('Lehman met Lehmans and [Lehman](/x/).', {'Lehman': 'lˈiːmən'})
    assert text == '[Lehman](/lˈiːmən/) met Lehmans and [Lehman](/x/).'


def test_sync_resolves_cue_words_in_order():
    spoken = words('It failed 228 votes to 205 and then 205 again')
    spec = studio.synced({'type': 'statement', 'lines': ['a', 'b'], 'sync': ['228', '205']}, spoken)
    assert spec['times'] == [0.6, 1.5]


def test_sync_reports_a_missing_cue_word():
    import pytest
    with pytest.raises(studio.ProductionError, match='seven'):
        studio.synced({'type': 'counter', 'to': 5, 'sync': ['seven']}, words('five four three'))


def test_quote_words_follow_the_narrator_including_ellipsis():
    spoken = words('One line read: Decisions by the Secretary may not be reviewed.')
    spec = studio.synced({'type': 'quote', 'text': 'Decisions by the Secretary … may not be reviewed.'}, spoken)
    assert len(spec['word_times']) == 9                                # one per displayed word
    assert spec['word_times'][:4] == [0.9, 1.2, 1.5, 1.8]
    assert spec['word_times'][4] == spec['word_times'][5] == 2.1       # "…" waits for "may"
    assert spec['word_times'][-1] == 3.0


def test_every_graphic_type_draws_a_frame():
    import graphics
    specs = [
        {'type': 'title', 'text': '2008', 'sub': 'SUB'},
        {'type': 'date', 'kicker': 'MONDAY', 'text': 'SEPTEMBER 15, 2008', 'sub': 'x'},
        {'type': 'counter', 'to': 777.68, 'decimals': 2, 'prefix': '-', 'arrow': 'down', 'label': 'x', 'times': [1.0]},
        {'type': 'chart', 'series': 'unemployment', 'from': '2006-01', 'to': '2010-12', 'unit': '%', 'pre': '2007-01',
         'annotations': [{'date': '2008-09', 'label': 'Lehman'}], 'times': [3.0]},
        {'type': 'quote', 'text': 'If we do not act', 'who': 'x', 'word_times': [0.1, 0.4, 0.7, 1.0, 1.3]},
        {'type': 'bars', 'title': 't', 'items': [{'label': 'a', 'value': 10}, {'label': 'b', 'value': 1}], 'times': [0.5, 1.5]},
        {'type': 'flow', 'nodes': [{'label': str(k), 'sub': 's'} for k in range(5)], 'times': [0.5, 1, 1.5, 2, 2.5]},
        {'type': 'icons', 'count': 13, 'marked': 12, 'title': 't', 'label': 'l', 'times': [0.5, 2.0]},
        {'type': 'statement', 'lines': ['$11.2 TRILLION', 'gone'], 'big': 0},
    ]
    for spec in specs:
        for t in (0.0, 1.2, 4.0):
            image = graphics.frame(spec, t, 4.0, graphics.dark_background())
            assert image.size == (graphics.W, graphics.H)


def test_score_sections_follow_the_chapters():
    import numpy as np
    import score
    audio = score.compose([0.0, 6.0], 12.0, ['hook', 'somber'], hits=[3.0], seed=2)
    assert audio.shape == (12 * score.SR, 2)
    assert np.isfinite(audio).all() and np.abs(audio).max() <= 0.97 + 1e-6
    assert np.sqrt(np.mean(audio[:6 * score.SR] ** 2)) > 0.01                  # both sections are audible
    assert np.sqrt(np.mean(audio[6 * score.SR:10 * score.SR] ** 2)) > 0.01


def test_ported_cc_by_licences_are_allowed_but_share_alike_is_not():
    from src.image_retriever import HistoricalImageRetriever as R
    assert R.allowed_license('CC BY 2.5 dk') and R.allowed_license('CC BY 3.0 us') and R.allowed_license('CC BY 4.0')
    assert not R.allowed_license('CC BY-SA 3.0') and not R.allowed_license('CC BY-NC 2.0')


def test_short_chunks_stay_short_and_break_at_punctuation():
    chunks = studio.short_chunks(words('Lehman was on its own. In the early hours of Monday, everything changed.'))
    texts = [' '.join(w['text'] for w in c) for c in chunks]
    assert all(len(c) <= 3 and len(t) <= 18 for c, t in zip(chunks, texts))
    assert 'own.' in texts[1].split()[-1] and texts[2].startswith('In')
    assert any(t.endswith('Monday,') for t in texts)


def test_short_captions_highlight_each_spoken_word_once():
    ass = studio.short_captions(words('We will not have an economy.'))
    events = [line for line in ass.splitlines() if line.startswith('Dialogue:')]
    assert len(events) == 6
    assert all(line.count(r'\c&H69BEE8&') == 1 for line in events)
    assert studio.ass_time(61.234) == '0:01:01.23'


def test_short_window_skips_fades_and_cards():
    timeline = dict(total=100.0, beats=[
        dict(start=0.8, speech_end=5.0, end=5.3),
        dict(start=5.3, speech_end=9.0, end=10.1),
        dict(start=12.9, card_start=10.1, speech_end=20.0, end=20.3),
        dict(start=20.3, speech_end=25.0, end=28.0)])
    t0, t1, cut, v0, v1 = studio.short_window(dict(beats=[0, 1]), timeline)
    assert (round(t0, 2), round(cut, 2)) == (0.6, 9.05)
    assert v0 == 1.2                      # after the opening fade from black
    assert round(v1, 2) == 9.5            # before the next chapter's fade-out (card at 10.1)
    t0, t1, cut, v0, v1 = studio.short_window(dict(beats=[2, 2]), timeline)
    assert round(v0, 2) == 13.45          # after the crossfade out of the chapter card
    assert v1 == 20.3                     # the next shot starts here
    t0, t1, cut, v0, v1 = studio.short_window(dict(beats=[3, 3]), timeline)
    assert round(v0, 2) == 20.85          # after the crossfade from the previous shot
    assert round(v1, 2) == round(t1, 2) == 26.4   # last beat: the window ends before the closing fade

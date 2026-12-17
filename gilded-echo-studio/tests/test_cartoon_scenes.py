"""Offline tests for the original animated cartoon scenes (scenes.py, graphic type "scene")."""
import numpy as np
import pytest

import graphics
import scenes

PRESETS = {
    'meeting': dict(left_label='NETFLIX', right_label='BLOCKBUSTER', left_count=3, right_count=2, prop='$50 MILLION', times=[0.5]),
    'store': dict(sign='NEW RELEASES', receipt='RENTAL\nLATE FEE', times=[0.5]),
    'counter': dict(receipt='RETURNED LATE\nEXTENDED VIEWING FEE', times=[0.5]),
    'couch': dict(people=3, screen='PLAY\nNo trip to the store'),
    'mail': {'from': 'WAREHOUSE', 'to': 'SUBSCRIBER'},
    'boardroom': dict(chair='THE BOARD', votes=4, times=[0.5]),
}


def render(spec, t, seconds=4.0):
    return np.asarray(graphics.frame(spec, t, seconds, graphics.dark_background()))


@pytest.mark.parametrize('preset', sorted(PRESETS))
def test_every_preset_fills_the_frame_and_moves(preset):
    spec = dict(type='scene', preset=preset, **PRESETS[preset])
    a, b = render(spec, 0.5), render(spec, 2.5)
    assert a.shape == (1080, 1920, 3)
    assert a.mean() > 12                      # a full illustrated picture, not the dark graphic background
    assert np.abs(a.astype(int) - b.astype(int)).mean() > 0.5    # people and props actually animate


def test_rendering_is_deterministic():
    spec = dict(type='scene', preset='meeting', **PRESETS['meeting'])
    assert np.array_equal(render(spec, 1.3), render(spec, 1.3))


def test_scenes_always_carry_an_illustration_tag():
    spec = dict(type='scene', preset='mail', **PRESETS['mail'])
    tagged, untagged = render(spec, 2.0), render(dict(spec, tag=''), 2.0)
    corner = (slice(55, 100), slice(1700, 1860))
    assert np.abs(tagged[corner].astype(int) - untagged[corner].astype(int)).sum() > 0


def test_walk_out_ends_with_the_chair_gone():
    spec = dict(type='scene', preset='boardroom', leave=True, times=[0.2])
    start, end = render(spec, 0.1, 6.0), render(spec, 5.9, 6.0)
    door = (slice(170, 520), slice(840, 1080))
    assert np.abs(start[door].astype(int) - end[door].astype(int)).mean() > 1


def test_receipt_text_fits_its_slip():
    from PIL import Image, ImageDraw
    frame = Image.new('RGBA', (1920, 1080))
    scenes.print_receipt(frame, dict(receipt='A VERY LONG RECEIPT LINE THAT MUST SHRINK\nFEE', times=[0]), 5.0, (100, 100), width=300)
    alpha = np.asarray(frame)[..., 3]
    cols = np.where(alpha.max(axis=0) > 0)[0]
    assert cols.min() >= 100 and cols.max() <= 400 + 1


def test_unknown_preset_is_rejected():
    with pytest.raises(KeyError):
        render(dict(type='scene', preset='spaceship'), 1.0)

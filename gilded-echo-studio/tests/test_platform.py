"""Tests for the platform foundations: settings, the doctor's preflight checks, usage measurement and pruning.

All offline and deterministic. External programs (ffmpeg) are replaced by fakes, except one test that runs the real
render plan against a tiny synthetic production with no ffmpeg involved.
"""
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

import doctor
import settings
import studio
import usage


# ---------------------------------------------------------------- settings

def test_defaults_reproduce_the_original_layout():
    config = settings.load({})
    assert config.output_root == settings.PROJECT_ROOT / 'output' / 'productions'
    assert config.tts_device == 'auto'
    assert config.workers is None and config.threads is None      # the profile decides
    assert config.profile == 'balanced' and config.encoder == 'auto' and config.export_quality == 'professional'
    assert config.subtitle_font == 'Arial'
    assert config.cost_per_machine_hour is None and config.cost_per_gb_month is None


def test_environment_overrides(tmp_path):
    config = settings.load({'GILDED_ECHO_OUTPUT_ROOT': str(tmp_path / 'out'), 'GILDED_ECHO_TTS_DEVICE': 'CPU',
                            'GILDED_ECHO_WORKERS': '3', 'GILDED_ECHO_FFMPEG_DIR': str(tmp_path / 'bin'),
                            'GILDED_ECHO_COST_PER_MACHINE_HOUR': '0.5', 'GILDED_ECHO_COST_PER_GB_MONTH': '0.02',
                            'GILDED_ECHO_SUBTITLE_FONT': 'Inter'})
    assert config.output_root == (tmp_path / 'out').resolve()
    assert config.tts_device == 'cpu'
    assert config.workers == 3
    assert config.ffmpeg == str(tmp_path / 'bin' / 'ffmpeg') and config.ffprobe == str(tmp_path / 'bin' / 'ffprobe')
    assert (config.cost_per_machine_hour, config.cost_per_gb_month) == (0.5, 0.02)
    assert config.subtitle_font == 'Inter'


@pytest.mark.parametrize('env, message', [
    ({'GILDED_ECHO_TTS_DEVICE': 'tpu'}, 'GILDED_ECHO_TTS_DEVICE'),
    ({'GILDED_ECHO_WORKERS': 'many'}, 'must be a number'),
    ({'GILDED_ECHO_WORKERS': '0'}, 'at least 1'),
    ({'GILDED_ECHO_COST_PER_GB_MONTH': '-1'}, 'at least 0'),
])
def test_bad_configuration_is_reported_by_name(env, message):
    with pytest.raises(settings.ConfigError, match=message):
        settings.load(env)


def test_explicit_device_is_used_as_given():
    assert settings.resolve_device('cpu') == 'cpu'
    assert settings.resolve_device('mps') == 'mps'


def test_font_folder_replaces_only_the_fonts_it_has(tmp_path):
    (tmp_path / 'heavy.otf').write_bytes(b'font')
    config = settings.load({'GILDED_ECHO_FONT_DIR': str(tmp_path)})
    assert settings.font_file('heavy', config) == (str(tmp_path / 'heavy.otf'), 0)
    assert settings.font_file('serif', config) == settings.FONTS['serif']          # falls back to the Mac font
    with pytest.raises(KeyError):
        settings.font_file('comic', config)


def test_secret_prefers_the_environment_and_is_never_on_settings(tmp_path):
    env_file = tmp_path / '.env'
    env_file.write_text('# keys\nexport PIXABAY_API_KEY="from-file"\nOTHER=1\n')
    assert settings.secret('PIXABAY_API_KEY', {}, env_file) == 'from-file'
    assert settings.secret('PIXABAY_API_KEY', {'PIXABAY_API_KEY': 'from-env'}, env_file) == 'from-env'
    assert settings.secret('MISSING_KEY', {}, env_file) == ''
    assert 'from-file' not in repr(settings.load({}))


# ---------------------------------------------------------------- doctor

FILTER_LIST = """Filters:
  T.. = Timeline support
  ------
""" + ''.join(f' .. {name:<16} V->V       description\n' for name in doctor.FILTERS)
ENCODER_LIST = """Encoders:
 V..... = Video
 ------
 V....D libx264              libx264 H.264
 A....D aac                  AAC (Advanced Audio Coding)
"""


def fake_ffmpeg(filters=FILTER_LIST, encoders=ENCODER_LIST, broken=()):
    def run(cmd, **kwargs):
        if Path(cmd[0]).name in broken:
            raise FileNotFoundError(cmd[0])
        out = {'-filters': filters, '-encoders': encoders}.get(cmd[-1], 'ffmpeg version test')
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr='')
    return run


def test_doctor_accepts_a_complete_ffmpeg():
    checks = doctor.check_ffmpeg(settings.load({'GILDED_ECHO_FFMPEG_DIR': '/x'}), fake_ffmpeg())
    assert [c.status for c in checks] == ['ok', 'ok', 'ok']


def test_doctor_names_the_missing_subtitles_filter():
    """The plain Homebrew ffmpeg has no libass: the burned-in captions would fail at the very end of a render."""
    without = FILTER_LIST.replace(' subtitles ', ' notsubs   ')
    checks = doctor.check_ffmpeg(settings.load({'GILDED_ECHO_FFMPEG_DIR': '/x'}), fake_ffmpeg(filters=without))
    assert checks[-1].status == 'fail'
    assert 'subtitles' in checks[-1].detail and 'ffmpeg-full' in checks[-1].detail


def test_doctor_reports_an_ffmpeg_that_cannot_run():
    checks = doctor.check_ffmpeg(settings.load({'GILDED_ECHO_FFMPEG_DIR': '/x'}), fake_ffmpeg(broken={'ffprobe'}))
    assert [(c.name, c.status) for c in checks] == [('ffmpeg', 'ok'), ('ffprobe', 'fail')]


def test_require_ffmpeg_stops_a_step_before_it_starts(monkeypatch):
    monkeypatch.setattr(doctor, '_ffmpeg_ok', lambda *a: 'missing: subtitles')
    with pytest.raises(studio.ProductionError, match='doctor.py'):
        doctor.require_ffmpeg()


def test_doctor_reports_missing_fonts_with_the_fix(tmp_path, monkeypatch):
    monkeypatch.setitem(settings.FONTS, 'heavy', (str(tmp_path / 'absent.ttc'), 0))
    check = doctor.check_fonts(settings.load({}))
    assert check.status == 'fail' and 'heavy' in check.detail and 'GILDED_ECHO_FONT_DIR' in check.detail


def test_doctor_never_prints_the_key(tmp_path):
    env_file = tmp_path / '.env'
    env_file.write_text('PIXABAY_API_KEY=super-secret\n')
    check = doctor.check_pixabay({}, env_file)
    assert check.status == 'ok' and 'super-secret' not in check.detail
    assert doctor.check_pixabay({}, tmp_path / 'none').status == 'warn'


def test_doctor_disk_and_memory_thresholds(tmp_path):
    usage_of = lambda free: (lambda path: type('U', (), {'free': free * 1e9})())
    assert doctor.check_disk(tmp_path / 'not' / 'yet', 30, usage_of(100)).status == 'ok'
    assert doctor.check_disk(tmp_path, 30, usage_of(5)).status == 'warn'
    assert doctor.check_memory(24).status == 'ok'
    assert doctor.check_memory(8).status == 'warn'


# ---------------------------------------------------------------- usage

@pytest.mark.parametrize('path, part', [
    ('nokia.mp4', 'deliverables'), ('nokia.part.mp4', 'other'), ('captions.srt', 'deliverables'),
    ('attribution.csv', 'deliverables'), ('thumbnails/a.jpg', 'deliverables'), ('shorts/01_x.mp4', 'deliverables'),
    ('shorts/01_x.srt', 'deliverables'), ('shorts/with_cover/01_x.mp4', 'deliverables'),
    ('shorts/01_x_cta.wav', 'narration and music'), ('shorts/01_x.ass', 'other'), ('render/shot_b0001_ab.mp4',
    'render cache'), ('visuals/assets/x.jpg', 'source media'), ('beats/beat_0001.wav', 'narration and music'),
    ('narration.wav', 'narration and music'), ('qa/qa_report.md', 'review and QA'), ('timeline.json', 'other'),
])
def test_files_are_sorted_into_parts(path, part):
    assert usage.category(Path(path)) == part


def test_storage_adds_up_every_file(tmp_path):
    (tmp_path / 'render').mkdir()
    (tmp_path / 'render' / 'shot_b0001_x.mp4').write_bytes(b'x' * 300)
    (tmp_path / 'doc.mp4').write_bytes(b'x' * 100)
    sizes = usage.storage(tmp_path)
    assert sizes['render cache'] == 300 and sizes['deliverables'] == 100 and sum(sizes.values()) == 400


def test_stale_clips_are_those_the_plan_does_not_use():
    names = ['shot_b0001a_new.mp4', 'shot_b0001a_old.mp4', 'shot_0003_legacy.mp4', 'card_01_new.mp4',
             'card_01_old.mp4', 'chapter_00.mp4', 'chapter_00.key', 'chapter_02.mp4', 'chapter_02.key',
             'visuals.mp4', 'music_bed.wav', 'shot_b0002_new.part.mp4']
    stale = usage.stale_render_files(names, {'shot_b0001a_new.mp4', 'card_01_new.mp4'}, chapters=2)
    assert stale == ['card_01_old.mp4', 'chapter_02.key', 'chapter_02.mp4', 'shot_0003_legacy.mp4',
                     'shot_b0001a_old.mp4']                       # a .part file may be in use: never listed


LOG = [dict(step='render', status='ok', seconds=1800.0), dict(step='render', status='failed', seconds=60.0),
       dict(step='render', status='ok', seconds=3600.0, machine='Darwin arm64, 14 cores, 24 GB', workers=5),
       dict(step='shorts', status='ok', seconds=200.0)]


def test_stage_times_keep_failures_apart():
    steps = usage.stage_times(LOG)
    assert steps['render'] == dict(runs=3, failed=1, cancelled=0, total_seconds=5460.0, longest_ok=3600.0,
                                   last_ok=3600.0, cpu_seconds=None, peak_rss_mb=None, profile=None)
    assert steps['shorts']['longest_ok'] == 200.0


def test_report_shows_no_money_without_configured_rates():
    sizes = dict.fromkeys(usage.CATEGORIES, 0) | {'deliverables': 2 * 10 ** 9, 'render cache': 10 ** 10}
    report = usage.build_report('doc', 1200.0, LOG, sizes, 4 * 10 ** 9, settings.load({}))
    assert report['cost'] is None
    assert report['compute']['longest_runs_seconds'] == 3800.0
    assert report['per_output_minute']['compute_seconds'] == 190.0
    assert report['machine'] == 'Darwin arm64, 14 cores, 24 GB'
    assert 'voice' in report['steps_not_logged'] and 'score' not in report['steps_not_logged']
    text = usage.render_markdown(report)
    assert 'No unit prices configured' in text and '$' not in text


def test_report_prices_only_with_configured_rates():
    config = settings.load({'GILDED_ECHO_COST_PER_MACHINE_HOUR': '2', 'GILDED_ECHO_COST_PER_GB_MONTH': '0.01'})
    sizes = dict.fromkeys(usage.CATEGORIES, 0) | {'deliverables': 2 * 10 ** 9, 'render cache': 10 ** 10}
    cost = usage.build_report('doc', 1200.0, LOG, sizes, 4 * 10 ** 9, config)['cost']
    assert cost['compute_longest_runs'] == pytest.approx(3800 / 3600 * 2, abs=1e-4)
    assert cost['storage_per_month_everything'] == pytest.approx(0.12)
    assert cost['storage_per_month_after_prune'] == pytest.approx(0.08)
    assert cost['storage_per_month_deliverables_only'] == pytest.approx(0.02)


# ---------------------------------------------------------------- render plan and prune

def tiny_production(tmp_path):
    """Two chapters, three beats, one still per beat; voice timings written as the voice step would."""
    script = dict(slug='tiny', title='Tiny', chapters=[
        dict(title='One', card=False, beats=[dict(text='First words here.', visual={}),
                                             dict(text='Second words here.', visual={})]),
        dict(title='Two', beats=[dict(text='Third words here.', visual={})])])
    root = tmp_path / 'tiny'
    (root / 'beats').mkdir(parents=True)
    (root / 'visuals').mkdir()
    beats, picks = [], {}
    for i, (start, end, chapter) in enumerate([(0.8, 4.0, 0), (4.0, 8.0, 0), (10.8, 14.0, 1)]):
        beat = dict(index=i, chapter=chapter, start=start, speech_end=end - 0.3, end=end, text='x')
        if i == 2:
            beat['card_start'] = 8.0
        beats.append(beat)
        words = [dict(text=w, start=0.2 * k, end=0.2 * k + 0.15) for k, w in enumerate(['w1', 'w2', 'w3'])]
        (root / 'beats' / f'beat_{i:04d}.json').write_text(json.dumps(dict(key='k', words=words)))
        image = root / 'visuals' / f'{i}.jpg'
        Image.new('RGB', (1920, 1080), (40 * i, 60, 80)).save(image)
        picks[str(i)] = dict(id=f'img-{i}', kind='image', local_path=str(image))
    (root / 'timeline.json').write_text(json.dumps(dict(total=17.0, beats=beats)))
    (root / 'visuals' / 'picks.json').write_text(json.dumps(picks))
    return script, root


def test_render_plan_names_every_clip_and_reuses_finished_ones(tmp_path, monkeypatch):
    script, root = tiny_production(tmp_path)
    timeline = json.loads((root / 'timeline.json').read_text())
    picks = json.loads((root / 'visuals' / 'picks.json').read_text())
    by_chapter, jobs = studio.plan_render(script, root, timeline, studio.shots_of(script, timeline, root), picks)
    clips = [s['clip'].name for chapter in by_chapter.values() for s in chapter]
    assert len(clips) == 4 and len(jobs) == 4                     # three shots and one chapter card, none rendered
    assert sum(name.startswith('card_01_') for name in clips) == 1
    assert not (root / 'render').exists()                          # planning writes nothing
    monkeypatch.setattr(studio, 'clip_ready', lambda path, seconds, tolerance=0.1: True)
    again, jobs = studio.plan_render(script, root, timeline, studio.shots_of(script, timeline, root), picks)
    assert jobs == [] and [s['clip'].name for c in again.values() for s in c] == clips   # same names: cached


def test_prune_lists_then_deletes_only_stale_clips(tmp_path, monkeypatch, capsys):
    script, root = tiny_production(tmp_path)
    monkeypatch.setattr(studio, 'clip_ready', lambda path, seconds, tolerance=0.1: True)
    timeline = json.loads((root / 'timeline.json').read_text())
    picks = json.loads((root / 'visuals' / 'picks.json').read_text())
    by_chapter, _ = studio.plan_render(script, root, timeline, studio.shots_of(script, timeline, root), picks)
    render = root / 'render'
    render.mkdir()
    keep = [s['clip'].name for chapter in by_chapter.values() for s in chapter] + ['chapter_00.mp4', 'visuals.mp4']
    for name in keep + ['shot_b0000_0123456789abcdef.mp4', 'chapter_05.mp4']:
        (render / name).write_bytes(b'x' * 10)
    assert studio.step_prune(script, root) == 20                   # dry run: reports, deletes nothing
    assert len(list(render.iterdir())) == len(keep) + 2
    assert 'dry run' in capsys.readouterr().out
    assert studio.step_prune(script, root, apply=True) == 20
    assert sorted(p.name for p in render.iterdir()) == sorted(keep)
    assert studio.step_prune(script, root, apply=True) == 0


# ---------------------------------------------------------------- licence policy

@pytest.mark.parametrize('licence, usable', [
    ('CC BY 4.0', True), ('CC BY 2.5 nl', True), ('Public domain', True), ('PDM', True), ('CC0', True),
    ('CC BY-SA 4.0', False), ('CC BY-NC 2.0', False), ('CC BY-ND 2.0', False), ('CC BY-NC-SA 3.0', False),
    ('cc-by-nc-4.0', False), ('GFDL', False), ('Attribution', False), ('', False),
])
def test_the_commons_search_helper_lists_only_licences_the_studio_accepts(licence, usable):
    import commons_search
    assert commons_search.usable(licence) is usable

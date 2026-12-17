"""Real procedural audio, editable editorial plans, and resumable music integration."""
import copy
import json

import numpy as np
import pytest
import soundfile as sf

import score
import studio
from compliance.provenance import checksum
from production import music
from production.contracts import validate_script
from production.preflight import _configuration


def documentary(title='An investigation into technology'):
    return {'slug':'music-test','title':title,'chapters':[
        {'title':'Origins','beats':[{'text':'Inventors ask questions about a new discovery.'}]},
        {'title':'The crisis','beats':[{'text':'The crash led to collapse and panic.'}]},
        {'title':'Lessons and recovery','beats':[{'text':'The future depends on resilience.'}]}]}


def test_plan_matches_chapter_story_and_is_stable_across_resume_and_worker_paths():
    script=documentary();plan=music.plan(script)
    assert plan['style']=='investigative'
    assert [s['mood'] for s in plan['sections']]==['curious','crisis','resolve']
    assert plan['sections'][1]['tempo']>plan['sections'][0]['tempo']
    assert music.plan(dict(script,slug='production',editorial_review={'note':'after playback'}))==plan
    other=documentary('An investigation into a different technology')
    assert music.plan(other)['seed']!=plan['seed']


def test_loss_remains_somber_and_does_not_force_a_cheerful_finale():
    script={'title':'A memorial after tragedy','chapters':[
        {'title':'Loss and aftermath','beats':[{'text':'Victims are remembered.'}]}]}
    plan=music.plan(script)
    assert plan['style']=='reflective' and plan['sections'][0]['mood']=='somber'


def test_explicit_editorial_controls_are_respected():
    script=documentary();script['score']={'style':'ambient','tempo':68,'energy':0.4,
        'seed':17,'moods':['hook','struggle','resolve'],'variation':2}
    script['chapters'][1]['music_mood']='somber'
    plan=music.plan(script)
    assert plan['style']=='ambient' and plan['variation']==2
    assert [s['tempo'] for s in plan['sections']]==[68,68,68]
    assert [s['mood'] for s in plan['sections']]==['hook','somber','resolve']
    variant=copy.deepcopy(script);variant['score']['variation']=3
    assert music.plan(variant)['seed']!=plan['seed']


def test_default_music_preserves_imported_tracks_and_explicit_silence():
    script=documentary()
    assert music.plan(script) is not None and music.plan(dict(script,score={})) is not None
    assert music.plan(dict(script,score=False)) is None
    assert music.plan(dict(script,music=['input://licensed.wav'])) is None
    assert music.plan(dict(script,music=['input://licensed.wav'],score=True)) is not None
    assert studio.step_score(dict(script,score=False),None) is None


@pytest.mark.parametrize('config',[{'moods':['unknown']},{'style':'unknown'},{'tempo':0},
    {'tempo':float('inf')},{'seed':True},{'seed':-1},{'energy':2},{'variation':'random'},
    {'surprise_paid_model':True},'invalid'])
def test_invalid_music_is_rejected_at_control_and_preflight_boundaries(config):
    script=documentary();script['score']=config
    with pytest.raises(ValueError):validate_script(script)
    with pytest.raises(ValueError):_configuration(script)


def test_real_audio_is_reproducible_but_different_films_get_different_music():
    script={'title':'A mystery about technology','score':{'seed':1},'chapters':[
        {'title':'Origins','beats':[{'text':'A new discovery invites questions.'}]}]}
    def audio(value):
        p=music.plan(value)
        return score.compose([0.0],4.0,[p['sections'][0]['mood']],tempo=p['tempo'],seed=p['seed'],
            style=p['style'],transpose=p['transpose_semitones'],arrangements=p['sections'])
    first=audio(script);again=audio(script);second=audio(dict(script,title='A mystery about another invention'))
    assert first.shape==(4*score.SR,2) and np.array_equal(first,again)
    assert np.isfinite(first).all() and np.abs(first).max()<=0.970001
    assert np.sqrt(np.mean(first**2))>0.01
    assert np.sqrt(np.mean((first-second)**2))>0.01


def test_atomic_audio_cache_is_verified_and_content_changes_invalidate_it(tmp_path,monkeypatch):
    script=documentary();calls=[]
    def synth(*args,**kwargs):
        calls.append(kwargs)
        return np.full((int(args[1]*score.SR),2),0.05,dtype=np.float32)
    monkeypatch.setattr(score,'compose',synth)
    monkeypatch.setenv('GILDED_ECHO_RUN_DIR',str(tmp_path))
    path=score.render(script,[0,2,4],6,tmp_path)
    before=path.stat().st_mtime_ns
    assert score.render(script,[0,2,4],6,tmp_path)==path and len(calls)==1
    assert path.stat().st_mtime_ns==before
    # A valid-length WAV with altered samples must not pass the checksum cache.
    sf.write(path,np.zeros((6*score.SR,2),dtype=np.float32),score.SR)
    score.render(script,[0,2,4],6,tmp_path)
    assert len(calls)==2
    changed=dict(script,title='A different investigation')
    score.render(changed,[0,2,4],6,tmp_path)
    assert len(calls)==3
    metadata=json.loads((tmp_path/'score.json').read_text())
    assert metadata['audio_sha256']==checksum(path) and sf.info(path).subtype=='PCM_24'
    records=json.loads((tmp_path/'.gilded_echo/runtime_licenses.json').read_text())
    assert records[-1]['provider_id']=='score-programmatic'
    assert records[-1]['audio_sha256']==checksum(path)


def test_composition_failure_preserves_the_previous_completed_soundtrack(tmp_path,monkeypatch):
    script=documentary()
    monkeypatch.setattr(score,'compose',lambda *a,**kw:np.zeros((6*score.SR,2),dtype=np.float32))
    path=score.render(script,[0,2,4],6,tmp_path);before=checksum(path)
    def failed(*args,**kwargs):raise RuntimeError('Synthetic interrupted composition')
    monkeypatch.setattr(score,'compose',failed)
    with pytest.raises(RuntimeError):score.render(dict(script,title='Changed film'),[0,2,4],6,tmp_path)
    assert checksum(path)==before and not (tmp_path/'score.part.wav').exists()


def test_studio_score_runs_without_a_manual_score_block(tmp_path):
    script={'title':'Quiet reflection','chapters':[{'title':'Loss and aftermath','beats':[
        {'text':'We remember those who were lost.','visual':{'graphic':{'type':'statement','lines':['Remember']}}}]}]}
    (tmp_path/'timeline.json').write_text(json.dumps({'total':3,'beats':[
        {'index':0,'chapter':0,'start':0.8,'end':3,'text':script['chapters'][0]['beats'][0]['text']}]}))
    path=studio.step_score(script,tmp_path)
    assert sf.info(path).frames==3*score.SR
    plan=json.loads((tmp_path/'score.json').read_text())['plan']
    assert plan['sections'][0]['mood']=='somber'


@pytest.mark.parametrize('starts,total', [([0,0],4),([1],4),([0],0),([0,5],4)])
def test_invalid_music_timing_is_rejected_before_allocation(starts,total):
    with pytest.raises(ValueError):score.compose(starts,total,['hook']*len(starts))

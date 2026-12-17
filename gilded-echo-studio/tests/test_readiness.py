"""Offline admission/reporting tests; synthetic inputs are not commercial clearance."""
import copy
from dataclasses import replace
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest
import soundfile as sf

from compliance.provenance import atomic_json,checksum
from costs.ledger import Ledger
from production import preflight,reporting
from production.preflight import PreflightFailure
import settings


@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_PROVIDER_REVIEW_ROOT',str(tmp_path/'provider-terms'))
    root=tmp_path/'production';root.mkdir()
    script={'slug':'production','title':'Synthetic original readiness fixture','chapters':[{'title':'Test','beats':[
        {'text':'This is a synthetic original test.','visual':{'graphic':{'type':'statement','lines':['TEST']}}}]}]}
    atomic_json(root/'timeline.json',{'total':6,'beats':[]})
    sf.write(root/'narration.wav',np.zeros(2400,dtype=np.float32),24000)
    image=root/'visuals/assets/original.jpg';image.parent.mkdir(parents=True);Image.new('RGB',(64,36)).save(image)
    atomic_json(root/'visuals/picks.json',{'0':{'local_path':str(image),'id':'fixture','provider':'Graphic','license':'original'}})
    policy=copy.deepcopy(json.loads(Path('config/financial_policy.v1.json').read_text()))
    policy_path=tmp_path/'policy.json';atomic_json(policy_path,policy)
    monkeypatch.setenv('GILDED_ECHO_FINANCE_DB',str(tmp_path/'finance.sqlite3'))
    monkeypatch.setenv('GILDED_ECHO_FINANCIAL_POLICY',str(policy_path))
    monkeypatch.delenv('GILDED_ECHO_EXECUTION_KIND',raising=False)
    monkeypatch.setattr(preflight,'effective_memory',lambda:{'available_gib':16,'total_gib':24,'cpu_cores':12})
    import doctor,encoding
    monkeypatch.setattr(doctor,'check_ffmpeg',lambda config:[doctor.Check('ffmpeg','ok','Synthetic tool fixture')])
    monkeypatch.setattr(doctor,'check_fonts',lambda config:doctor.Check('fonts','ok','Synthetic font fixture'))
    monkeypatch.setattr(encoding,'plan',lambda *a:SimpleNamespace(final=SimpleNamespace(name='libx264',hardware=False),describe=lambda:'Synthetic software encoder'))
    config=settings.load({'GILDED_ECHO_ENCODER':'software','GILDED_ECHO_PROFILE':'balanced','GILDED_ECHO_OUTPUT_ROOT':str(tmp_path)})
    return root,script,config,policy_path,policy


def evaluate(setup,**kwargs):
    root,script,config,*_=setup
    return preflight.evaluate(script,root,['render'],config=config,**kwargs)


def test_valid_render_check_uses_balanced_and_preserves_unpriced_costs(setup):
    report=evaluate(setup)
    assert report['can_start_production'] and report['profile']=='balanced'
    assert report['export_quality']=='professional'
    price=next(r for r in report['checks'] if r['id']=='pricing.cloud')
    assert price['status']=='WARN' and price['measurements']['estimate_for_policy_max_duration_usd'] is None


def test_preflight_honors_stronger_saas_execution_context(setup,monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_COMPLIANCE_CONTEXT','commercial_saas')
    assert evaluate(setup)['compliance_context']=='commercial_saas'


def test_personal_context_cannot_bypass_commercial_production_checks(setup,monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_COMPLIANCE_CONTEXT','personal')
    assert 'compliance.context' in evaluate(setup)['failed_checks']


def test_saved_contact_is_available_to_provider_preflight(setup,monkeypatch):
    root,script,config,*_=setup
    script['chapters'][0]['beats'][0]['visual']={'commons':['File:Synthetic fixture.jpg']}
    monkeypatch.setattr(settings,'secret',lambda name:'contact@example.test' if name=='GILDED_ECHO_WIKIMEDIA_CONTACT' else '')
    report=preflight.evaluate(script,root,['visuals'],config=config)
    assert next(c for c in report['checks'] if c['id']=='api.wikimedia')['status']=='PASS'


@pytest.mark.parametrize('budget',['0','-1','2','NaN','Infinity'])
def test_budget_is_positive_finite_and_within_policy(setup,budget):
    assert evaluate(setup,budget_usd=budget)['can_start_production'] is False


def test_preflight_does_not_create_or_admit_financial_jobs(setup):
    path=Path(os.environ['GILDED_ECHO_FINANCE_DB'])
    assert not path.exists()
    assert evaluate(setup)['can_start_production']
    assert not path.exists()


def test_pending_zero_dollar_request_still_blocks_resume(setup):
    root,*_=setup;book=Ledger();book.register('fixture',root)
    book.reserve('fixture','render','local','stage',{'wall_seconds':1},billing='local')
    report=evaluate(setup)
    assert 'budget.reconciliation' in report['failed_checks']


def test_resuming_stage_does_not_consume_another_production_start(setup):
    root,*_=setup;book=Ledger();book.register('fixture',root)
    reservation=book.reserve('fixture','voice','local','stage',{'wall_seconds':10,'production_starts':1},billing='local')
    book.settle(reservation,{'wall_seconds':1,'production_starts':1})
    assert evaluate(setup)['can_start_production']


def test_kill_and_suspend_are_visible_before_work(setup):
    root,*_=setup;book=Ledger();book.register('fixture',root)
    book.admin('kill',production='fixture',actor='synthetic-test',reason='Test',value=True)
    assert 'budget.administrative_controls' in evaluate(setup)['failed_checks']


def test_low_available_memory_blocks_without_destroying_checkpoint(setup,monkeypatch):
    root,script,config,*_=setup;before=checksum(root/'narration.wav')
    monkeypatch.setattr(preflight,'effective_memory',lambda:{'available_gib':0.1,'total_gib':24})
    with pytest.raises(PreflightFailure):preflight.require(script,root,['render'],config=config)
    assert checksum(root/'narration.wav')==before
    assert 'memory.capacity' in json.loads((root/'preflight_report.json').read_text())['failed_checks']


def test_low_disk_capacity_is_critical(setup,monkeypatch):
    monkeypatch.setattr(preflight.shutil,'disk_usage',lambda path:SimpleNamespace(free=1024))
    assert 'disk.capacity' in evaluate(setup)['failed_checks']


def test_corrupt_timeline_and_audio_are_not_silently_replaced(setup):
    root,*_=setup;(root/'timeline.json').write_text('corrupt');(root/'narration.wav').write_bytes(b'not audio')
    report=evaluate(setup)
    assert {'checkpoint.timeline','input.narration_audio'}<=set(report['failed_checks'])
    assert (root/'timeline.json').read_text()=='corrupt'


def test_missing_selected_asset_stops_before_render(setup):
    root,*_=setup;next((root/'visuals/assets').iterdir()).unlink()
    assert 'input.visual_assets' in evaluate(setup)['failed_checks']


def test_environment_only_never_authorizes_a_documentary(setup):
    root,_,config,*_=setup
    report=preflight.evaluate(None,root,['package'],config=config)
    assert report['environment_only'] and report['can_start_production'] is False


def test_unknown_cloud_quote_fails_closed(setup,monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_EXECUTION_KIND','cloud')
    assert 'pricing.cloud' in evaluate(setup)['failed_checks']


def test_required_models_are_checked_without_generating_or_downloading(setup,monkeypatch):
    root,script,config,*_=setup
    monkeypatch.setattr(preflight,'voice_generation_needed',lambda *a:True)
    monkeypatch.setattr(preflight,'local_model_files',lambda voice:{'weights':False})
    report=preflight.evaluate(script,root,['voice'],config=config)
    assert {'model.kokoro_cache','provider.kokoro-voice-bm_george'}<=set(report['failed_checks'])


def test_validated_voice_cache_does_not_require_unused_model_weights(setup,monkeypatch):
    root,script,config,*_=setup
    monkeypatch.setattr(preflight,'voice_generation_needed',lambda *a:False)
    monkeypatch.setattr(preflight,'local_model_files',lambda *a:pytest.fail('must not require or download an unused model'))
    report=preflight.evaluate(script,root,['voice'],config=config)
    assert 'model.kokoro_cache' not in {r['id'] for r in report['checks']}


def test_benchmark_requires_five_authored_short_stories_and_research(setup):
    root,script,config,*_=setup
    report=preflight.evaluate(script,root,['package'],config=config,benchmark=True)
    assert {'benchmark.shorts','benchmark.research'}<=set(report['failed_checks'])
    script['shorts']=[{'slug':'fixture-'+str(n),'title':'Fixture','beats':[0,0],
        'editorial':{'hook':'Authored test hook','context':'Authored test context','conclusion':'Authored test conclusion'}} for n in range(5)]
    script['research']=[{'claim':'Synthetic fixture only','status':'verified','sources':[{'url':'https://example.org/fixture'}]}]
    report=preflight.evaluate(script,root,['package'],config=config,benchmark=True)
    assert not any(r.startswith('benchmark.') for r in report['failed_checks'])


@pytest.mark.parametrize('patch',[{'shorts':[{'slug':'x','beats':[0,999]}]},{'speed':float('nan')},{'chapters':[]},{'slug':'../escape'}])
def test_bad_production_configuration_is_critical(setup,patch):
    root,script,config,*_=setup;script.update(patch)
    report=preflight.evaluate(script,root,['package'],config=config)
    assert 'configuration' in report['failed_checks'] and not report['can_start_production']


def test_report_bundle_never_invents_missing_qa_gpu_or_costs(setup):
    root,script,*_=setup
    manifest=reporting.write(script,root)
    performance=json.loads((root/'performance_report.json').read_text())
    quality=json.loads((root/'quality_report.json').read_text())
    assert manifest['status']=='reports_incomplete'
    assert performance['gpu']['processing_seconds'] is None and performance['usage_and_costs'] is None
    assert performance['baseline_comparison']['available'] is False
    assert quality['status']=='NOT_EVALUATED' and quality['human_editorial_approval'] is False


def test_report_bundle_preserves_actual_estimated_and_failed_cost_distinctions(setup):
    root,script,*_=setup
    atomic_json(root/'cost_report.json',{'coverage_complete':False,'actual_provider_reported_usd':'0.12',
        'known_cost_subtotal_usd':'0.20','total_production_cost_usd':None,'estimated_cloud_execution_usd':None,
        'cost_of_failed_attempts_usd':{'actual':'0.01','estimated':'0.02'}})
    (root/'qa').mkdir();atomic_json(root/'qa/qa_report.json',{'status':'BLOCKED','blockers':['Synthetic test evidence gap']})
    atomic_json(root/'production_log.json',[{'step':'render','status':'failed','seconds':2,'cpu_seconds':3,'peak_rss_mb':10,'resources':{'peak_gpu_percent':8}}])
    reporting.write(script,root)
    performance=json.loads((root/'performance_report.json').read_text())
    assert performance['cpu_seconds']==3 and performance['gpu']['peak_device_percent']==8
    assert performance['usage_and_costs']['actual_provider_reported_usd']=='0.12'
    assert performance['usage_and_costs']['total_production_cost_usd'] is None
    assert json.loads((root/'quality_report.json').read_text())['status']=='BLOCKED'


def test_benchmark_runner_cannot_reach_executor_after_preflight_failure(setup,monkeypatch):
    import sys
    import production_benchmark
    root,script,config,*_=setup
    source=root.parent/'request.json';atomic_json(source,script)
    monkeypatch.setattr(settings,'get',lambda:config)
    def denied(*a,**kw):raise PreflightFailure('Synthetic preflight refusal')
    monkeypatch.setattr(production_benchmark,'require',denied)
    from production.execution import LocalExecution
    monkeypatch.setattr(LocalExecution,'run',lambda *a,**kw:pytest.fail('must not start production'))
    monkeypatch.setattr(sys,'argv',['production_benchmark','--script',str(source),'--budget-usd','1'])
    assert production_benchmark.main()==2


def test_controlled_runner_cannot_have_two_owners(setup):
    import production_benchmark
    root,*_=setup
    with production_benchmark.runner_lock(root):
        with pytest.raises(PreflightFailure):
            with production_benchmark.runner_lock(root):pass


def test_original_graphics_never_initialize_external_retriever(setup,monkeypatch):
    import studio
    import src.image_retriever as retrieval
    root,script,*_=setup
    monkeypatch.setattr(retrieval,'HistoricalImageRetriever',lambda *a,**kw:pytest.fail('No external retriever needed for original graphics'))
    monkeypatch.setattr(studio,'shots_of',lambda *a:[{'index':0,'text':'Synthetic test','visual':{'graphic':{'type':'statement'}},'start':0,'end':6,'beats':[0]}])
    source=root/'visuals/assets/original.jpg'
    monkeypatch.setattr(studio,'graphic_asset',lambda *a:{'id':'original-test','provider':'Graphic','license':'original','source':'','local_path':str(source)})
    result=studio.step_visuals(script,root,'',set())
    assert result['vision']['model_calls']==0 and (root/'visuals/picks.json').exists()


def test_unresolved_graphic_stops_without_creating_placeholder_export(setup,monkeypatch):
    import studio
    from errors import ProductionError
    root,script,*_=setup
    monkeypatch.setattr(studio,'shots_of',lambda *a:[{'index':0,'text':'Synthetic test','visual':{'graphic':{'type':'invalid'}},'start':0,'end':6}])
    def invalid(*a):raise ValueError('Synthetic invalid graphic')
    monkeypatch.setattr(studio,'graphic_asset',invalid)
    with pytest.raises(ProductionError):studio.step_visuals(script,root,'',set())
    assert json.loads((root/'visuals/picks.json').read_text())=={}
    assert not (root/'production.mp4').exists()


def test_blocked_qa_stops_cli_stage_after_writing_reason(setup,monkeypatch):
    import studio
    from errors import ProductionError
    root,script,*_=setup
    monkeypatch.setattr(studio,'step_qa',lambda *a:{'status':'BLOCKED','total':20})
    with pytest.raises(ProductionError):studio.run_step('qa',script,root,SimpleNamespace(),None,set())
    assert json.loads((root/'.gilded_echo/quality_stop.json').read_text())['status']=='BLOCKED'


def test_controlled_resume_checks_only_pending_work_and_allows_editorial_assessment(setup,monkeypatch):
    import production_benchmark as runner
    from production.execution import LocalExecution
    import monitor
    import argparse
    root,script,config,*_=setup
    monkeypatch.setattr(runner,'STAGES',['qa'])
    checked=[];submitted=[]
    monkeypatch.setattr(runner,'require',lambda *a,**kw:checked.append(a[2]))
    def fake_run(*a,**kw):
        submitted.append('qa');atomic_json(root/'qa/qa_report.json',{'status':'READY FOR HUMAN REVIEW'});return 0
    monkeypatch.setattr(LocalExecution,'run',fake_run)
    monkeypatch.setattr(monitor,'Monitor',lambda **kw:SimpleNamespace(__enter__=lambda:None,__exit__=lambda *a:None,summary=lambda:{}))
    args=SimpleNamespace(script=root/'script.json',profile='balanced',budget_usd='1',contact=None,resume=False)
    assert runner.execute(args,config,script,root,argparse.ArgumentParser())==0
    args.resume=True
    assert runner.execute(args,config,script,root,argparse.ArgumentParser())==0
    assert checked==[['qa']] and submitted==['qa']
    script['editorial_review']={'story':{'score':15,'note':'Synthetic post-playback assessment'}}
    assert runner.execute(args,config,script,root,argparse.ArgumentParser())==0
    assert checked==[['qa'],['qa']] and submitted==['qa','qa']
    state=json.loads((root/'.gilded_echo/controlled_run.json').read_text())
    assert len(state['assessment_updates'])==1
    script['chapters'][0]['beats'][0]['text']='Changed production narration must not reuse an old run'
    with pytest.raises(SystemExit):runner.execute(args,config,script,root,argparse.ArgumentParser())


def test_no_critical_preflight_failure_starts_a_paid_operation(setup,monkeypatch):
    import production_benchmark as runner
    from production.execution import LocalExecution
    import sys
    root,script,config,*_=setup
    source=root.parent/'actual-request.json';atomic_json(source,script)
    monkeypatch.setattr(settings,'get',lambda:config)
    monkeypatch.setattr(preflight,'effective_memory',lambda:{'available_gib':0.01,'total_gib':24})
    monkeypatch.setattr(LocalExecution,'run',lambda *a,**kw:pytest.fail('critical preflight may not launch production'))
    monkeypatch.setattr(sys,'argv',['benchmark','--script',str(source),'--budget-usd','1'])
    assert runner.main()==2
    assert not (root/'.gilded_echo/controlled_run.json').exists()


def test_real_stage_execution_supports_benchmark_without_launch_observer(tmp_path):
    import sys
    from production.execution import LocalExecution
    lines=[]
    code=LocalExecution().run([sys.executable,'-c','print("original subprocess fixture")'],
        environment=os.environ.copy(),cwd=tmp_path,timeout=10,check_control=lambda:None,
        progress=lines.append,log_path=tmp_path/'stage.log',on_start=None)
    assert code==0 and lines==['original subprocess fixture']
    assert (tmp_path/'stage.log').read_text().strip()=='original subprocess fixture'


def test_launch_observer_failure_terminates_owned_process(tmp_path):
    import sys
    from production.execution import LocalExecution
    owned=[]
    def broken_observer(pid,identity):
        owned.append(pid)
        raise RuntimeError('Synthetic observer failure')
    with pytest.raises(RuntimeError,match='Synthetic observer failure'):
        LocalExecution().run([sys.executable,'-c','import time; time.sleep(60)'],
            environment=os.environ.copy(),cwd=tmp_path,timeout=10,check_control=lambda:None,
            progress=lambda line:None,log_path=tmp_path/'stage.log',on_start=broken_observer)
    assert len(owned)==1
    with pytest.raises(ProcessLookupError):os.kill(owned[0],0)


@pytest.mark.parametrize('patch',[{'research':'malformed'},{'research':[None]},
    {'research':[{'claim':'test','sources':['not a source object']}]},
    {'chapters':[{'beats':[{'text':'Test','visual':'malformed'}]}]},
    {'chapters':[{'beats':[{'text':'Test','visual':{'graphic':'malformed'}}]}]},
    {'shorts':[{'slug':'fixture','beats':[0,0],'editorial':'malformed'}]}])
def test_malformed_nested_configuration_returns_a_report_before_probing(setup,patch,monkeypatch):
    root,script,config,*_=setup;script.update(patch)
    monkeypatch.setattr(preflight,'effective_memory',lambda:pytest.fail('reject invalid configuration before tool checks'))
    report=preflight.evaluate(script,root,['visuals','package'],config=config,benchmark=True)
    assert report['failed_checks']==['configuration'] and not report['can_start_production']


@pytest.mark.parametrize('total',[0,-1,'NaN'])
def test_invalid_checkpoint_duration_is_reported_without_overwriting(setup,total):
    root,*_=setup
    atomic_json(root/'timeline.json',{'total':total})
    before=checksum(root/'timeline.json')
    report=evaluate(setup)
    assert 'checkpoint.timeline' in report['failed_checks'] and checksum(root/'timeline.json')==before

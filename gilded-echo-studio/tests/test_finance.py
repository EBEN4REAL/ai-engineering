"""Preventive financial controls: real SQLite transactions, no paid provider calls."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from costs.ledger import FinancialStop, Ledger
from costs.pricing import Registry, dollars, money
from costs.reports import monthly, production_report, profitability

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture
def book(tmp_path):
    policy=json.loads((ROOT/'config/financial_policy.v1.json').read_text())
    policy['daily_budget_usd']='10'
    policy['monthly_budget_usd']='20'
    registry=json.loads((ROOT/'config/pricing.v1.json').read_text())
    registry['rates']=[dict(provider='test-api',kind='llm',metric=m,usd_per_unit='0.01',
                            effective_date='2026-12-10',source='Synthetic test tariff, not a market quote')
                       for m in ('input_tokens','output_tokens')]
    registry['rates'] += [dict(provider='test-api',kind='image_generation',metric='image_generation_requests',
                              usd_per_unit='0.5',effective_date='2026-12-10',source='Synthetic test tariff')]
    policy_path,registry_path=tmp_path/'policy.json',tmp_path/'registry.json'
    policy_path.write_text(json.dumps(policy))
    registry_path.write_text(json.dumps(registry))
    ledger=Ledger(tmp_path/'ledger.sqlite3',policy_path,registry_path)
    ledger.register('p',tmp_path/'production','tenant')
    return ledger


def reserve(book,units=None,**kwargs):
    return book.reserve('p','script','test-api','llm',units or {'input_tokens':10,'output_tokens':10},billing='external',**kwargs)


def event(book,key):
    with book.connect() as db:
        return dict(db.execute('SELECT * FROM reservations WHERE id=?',(key,)).fetchone())


def evidence():
    return {'actual_cost_source':'provider_invoice','provider_reference':'synthetic-test-invoice'}


def test_money_rounds_exposure_up_and_rejects_non_finite():
    assert money('0.0000001')==1 and dollars(1)=='0.000001'
    for value in ('NaN','Infinity','-1'):
        with pytest.raises(ValueError):
            money(value)


def test_no_default_market_prices_or_verified_cost_claims(book):
    default=Registry()
    assert default.cloud_quote(10) is None
    assert not default.data['rates']
    report=production_report(book,'p',probe_outputs=False)
    assert report['cost_per_documentary_package_usd'] is None
    assert report['coverage_complete'] is False
    assert report['total_cost_is_verified'] is False


def test_reservation_prevents_overspending_before_provider_call(book):
    key=reserve(book,{'input_tokens':40,'output_tokens':40})
    assert event(book,key)['reserved']==800000
    with pytest.raises(FinancialStop,match='production monetary'):
        reserve(book,{'input_tokens':11,'output_tokens':10})
    assert (Path(book.path).parent/'production/.gilded_echo/finance_checkpoint.json').exists()


def test_reconciliation_releases_unused_reservation(book):
    key=reserve(book,{'input_tokens':40,'output_tokens':40})
    book.settle(key,{'input_tokens':1,'output_tokens':1})
    assert event(book,key)['estimate']==20000
    reserve(book,{'input_tokens':40,'output_tokens':40})


def test_actual_charge_replaces_estimate_without_double_counting(book):
    key=reserve(book)
    book.settle(key,{'input_tokens':5,'output_tokens':5},actual_usd='0.07',metadata=evidence())
    report=production_report(book,'p',probe_outputs=False)
    assert report['actual_provider_reported_usd']=='0.07'
    assert report['estimated_operations_usd']=='0'
    assert report['total_actual_plus_estimated_usd']=='0.07'


def test_actual_charges_require_evidence(book):
    key=reserve(book)
    with pytest.raises(ValueError,match='evidence'):
        book.settle(key,actual_usd='0.1')
    assert event(book,key)['status']=='pending'


def test_unknown_external_price_fails_closed(book):
    with pytest.raises(FinancialStop,match='no configured price'):
        book.reserve('p','generation','unknown','transcription',{'seconds':10},billing='external')


def test_uncertain_failed_paid_request_keeps_full_exposure(book):
    key=reserve(book,{'input_tokens':40,'output_tokens':40})
    book.settle(key,{'input_tokens':1,'output_tokens':1},failed=True)
    assert event(book,key)['status']=='uncertain'
    with pytest.raises(FinancialStop):
        reserve(book,{'input_tokens':11,'output_tokens':10})


def test_provider_confirmed_no_charge_can_release_failed_exposure(book):
    key=reserve(book,{'input_tokens':40,'output_tokens':40})
    book.settle(key,{'input_tokens':0,'output_tokens':0},failed=True,confirmed_no_charge=True,metadata={'no_charge_evidence':'synthetic provider confirmation'})
    assert event(book,key)['status']=='failed'
    reserve(book,{'input_tokens':40,'output_tokens':40})


def test_actual_overrun_is_recorded_and_blocks_further_work(book):
    key=reserve(book)
    book.settle(key,{'input_tokens':10,'output_tokens':10},actual_usd='1.2',metadata=evidence())
    assert event(book,key)['actual']==1200000
    with pytest.raises(FinancialStop,match='exceeded'):
        book.check('p')


def test_settlement_is_not_double_counted(book):
    key=reserve(book)
    book.settle(key)
    with pytest.raises(ValueError,match='already reconciled'):
        book.settle(key)


def test_idempotency_key_refuses_duplicate_submission(book):
    reserve(book,idempotency_key='provider-call-1')
    with pytest.raises(FinancialStop,match='duplicate'):
        reserve(book,idempotency_key='provider-call-1')


def test_token_quotas_include_in_flight_work(book):
    book.policy['operation_limits']['output_tokens']=15
    reserve(book)
    with pytest.raises(FinancialStop,match='output_tokens'):
        reserve(book)


def test_failed_requests_and_retries_consume_quota(book):
    key=book.reserve('p','visuals','media','external_api',{'api_requests':1},billing='nonpremium',attempt=1)
    book.settle(key,{},failed=True,confirmed_no_charge=True,metadata={'no_charge_evidence':'synthetic provider confirmation'})
    used=json.loads(event(book,key)['used_units'])
    assert used['api_requests']=='1' and used['retries']=='1'


def test_retry_limit_blocks_before_next_request(book):
    with pytest.raises(FinancialStop,match='retry'):
        reserve(book,attempt=4)


@pytest.mark.parametrize('kind,metric',[('image_generation','image_generation_requests'),('video_generation','video_generation_requests')])
def test_premium_generation_requires_authorization_and_quota(book,kind,metric):
    with pytest.raises(FinancialStop,match='not authorized'):
        book.reserve('p','generation','test-api',kind,{metric:1},billing='external')
    book.admin('resume',actor='test',reason='test only',production='p')
    book.policy['premium_generation_enabled']=True
    with pytest.raises(FinancialStop):
        book.reserve('p','generation','test-api',kind,{},billing='external',premium_authorized=True)


def test_daily_and_monthly_limits_span_productions(book,tmp_path):
    book.policy['daily_budget_usd']='0.3'
    reserve(book)
    book.register('other',tmp_path/'other','tenant')
    with pytest.raises(FinancialStop,match='daily monetary'):
        book.reserve('other','script','test-api','llm',{'input_tokens':10,'output_tokens':10},billing='external')


def test_unresolved_reservations_still_count_after_midnight(book):
    now=['2026-12-10T23:59:00+00:00']
    book.clock=lambda:now[0]
    book.policy['daily_budget_usd']='0.3'
    reserve(book)
    now[0]='2026-12-11T00:01:00+00:00'
    with pytest.raises(FinancialStop,match='daily monetary'):
        reserve(book)


def test_different_tenants_have_separate_daily_budgets(book,tmp_path):
    book.policy['daily_budget_usd']='0.2'
    reserve(book)
    book.register('other',tmp_path/'other','another-tenant')
    book.reserve('other','script','test-api','llm',{'input_tokens':10,'output_tokens':10},billing='external')


def test_atomic_concurrent_reservations_cannot_oversubscribe(book):
    def attempt(i):
        try:
            reserve(book,{'input_tokens':10,'output_tokens':10})
            return True
        except FinancialStop:
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        admitted=list(pool.map(attempt,range(12)))
    assert sum(admitted)==5
    with book.connect() as db:
        assert db.execute('SELECT sum(reserved) FROM reservations').fetchone()[0]==1000000


def test_maximum_concurrent_jobs_and_kill_switch(book,tmp_path):
    first,_=book.start_job('p','render')
    book.register('other',tmp_path/'other','tenant')
    with pytest.raises(FinancialStop,match='concurrent'):
        book.start_job('other','render')
    book.admin('kill',production='p',actor='operator',reason='test shutdown',value=True)
    with pytest.raises(FinancialStop,match='kill switch'):
        book.check('p',first)
    book.finish_job(first,'blocked')


def test_suspension_only_blocks_new_jobs(book):
    first,_=book.start_job('p','render')
    book.admin('suspend',actor='operator',reason='test',value=True)
    book.check('p',first)
    book.finish_job(first,'completed')
    with pytest.raises(FinancialStop,match='suspended'):
        book.start_job('p','voice')


def test_deadline_enforcement(book):
    job,_=book.start_job('p','render')
    with book.transaction() as db:
        db.execute('UPDATE jobs SET deadline=? WHERE id=?',(time.time()-1,job))
    with pytest.raises(FinancialStop,match='duration'):
        book.check('p',job)


def test_cumulative_duration_counts_failed_stages(book):
    book.policy['max_execution_seconds']=10
    key=book.reserve('p','render','local','stage',{'wall_seconds':10})
    book.settle(key,{'wall_seconds':10},failed=True)
    with pytest.raises(FinancialStop,match='cumulative'):
        book.start_job('p','render')


def test_uncertain_stage_time_cannot_be_erased_by_a_crash(book):
    book.policy['max_execution_seconds']=10
    book.reserve('p','render','local','stage',{'wall_seconds':10})
    with pytest.raises(FinancialStop,match='cumulative'):
        book.start_job('p','render')


def test_topup_requires_actor_reason_and_audit_entry(book):
    with pytest.raises(ValueError):
        book.admin('topup',production='p',amount='1',actor='',reason='')
    book.admin('topup',production='p',amount='0.5',actor='operator',reason='approved test allowance')
    with book.connect() as db:
        assert db.execute('SELECT budget FROM productions WHERE id=?',('p',)).fetchone()[0]==1500000
        assert db.execute('SELECT count(*) FROM audit').fetchone()[0]==1


def test_report_includes_failed_costs_without_faking_cloud_cost(book):
    key=reserve(book)
    book.settle(key,{'input_tokens':10,'output_tokens':10},actual_usd='0.1',failed=True,metadata=evidence())
    local=book.reserve('p','render','local','stage',{'wall_seconds':20})
    book.settle(local,{'wall_seconds':10})
    report=production_report(book,'p',probe_outputs=False)
    assert report['cost_of_failed_operations']['actual_provider_usd']=='0.1'
    assert report['production_duration_seconds']==10
    assert report['estimated_cloud_execution_usd'] is None
    assert report['gpu_processing_duration_seconds'] is None
    assert report['cost_by_provider']['test-api']['actual_provider_usd']=='0.1'


def test_rates_are_snapshotted_for_later_reconciliation(book):
    key=reserve(book)
    book.registry.data['rates'][0]['usd_per_unit']='1000'
    book.settle(key,{'input_tokens':5,'output_tokens':5})
    assert event(book,key)['estimate']==100000


def test_monthly_summary_and_full_allowance_profitability(book):
    book.clock=lambda:'2026-12-10T12:00:00+00:00'
    key=reserve(book)
    book.settle(key)
    result=monthly(book,'2026-12','tenant')
    assert result['estimated_usd']=='0.2' and result['productions']==1
    scenario=profitability('9.99',2,'2','10',100,'0.5')
    assert scenario['target_70_percent_met'] is False
    assert scenario['maximum_all_in_cost_for_70_percent_margin_usd']=='2.9970'


def test_unpriced_or_non_finite_rate_registry_is_rejected(tmp_path):
    data=json.loads((ROOT/'config/pricing.v1.json').read_text())
    data['rates']=[dict(provider='x',kind='llm',metric='input_tokens',usd_per_unit='NaN',effective_date='2026-12-10',source='invalid')]
    path=tmp_path/'bad.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        Registry(path)


@pytest.fixture
def active(book,monkeypatch):
    from costs import runtime
    monkeypatch.setattr(runtime,'ledger',lambda:book)
    monkeypatch.setenv('GILDED_ECHO_FINANCE_PRODUCTION','p')
    monkeypatch.setenv('GILDED_ECHO_FINANCE_STAGE','test')
    monkeypatch.delenv('GILDED_ECHO_FINANCE_JOB',raising=False)
    return runtime


def test_paid_operation_failure_retains_uncertain_exposure(active,book):
    with pytest.raises(ConnectionError):
        with active.operation('test-api','llm',{'input_tokens':10,'output_tokens':10},billing='external'):
            raise ConnectionError('provider timeout after request submission')
    with book.connect() as db:
        row=db.execute('SELECT * FROM reservations').fetchone()
        assert row['status']=='uncertain' and row['reserved']==200000


def test_stage_failure_is_checkpointed_and_metered(active,book,tmp_path):
    with pytest.raises(RuntimeError):
        with active.stage(tmp_path,'render'):
            raise RuntimeError('encoder failure')
    with book.connect() as db:
        assert db.execute('SELECT status FROM jobs').fetchone()[0]=='failed'
        row=db.execute("SELECT * FROM reservations WHERE kind='stage'").fetchone()
        assert row['status']=='failed' and float(json.loads(row['used_units'])['wall_seconds'])>=0


def test_live_kill_switch_interrupts_only_the_active_application_stage(active,book,tmp_path):
    import threading
    worker=threading.Timer(0.05,lambda:book.admin('kill',production='p',value=True,actor='operator',reason='test live stop'))
    worker.start()
    try:
        with pytest.raises(FinancialStop,match='kill switch'):
            with active.stage(tmp_path,'render'):
                time.sleep(3)
    finally:
        worker.join()
    assert (tmp_path/'production/.gilded_echo/finance_checkpoint.json').exists()


def test_live_execution_deadline_interrupts_a_running_stage(active,book,tmp_path):
    book.policy['max_execution_seconds']=1
    with pytest.raises(FinancialStop,match='duration'):
        with active.stage(tmp_path,'render'):
            time.sleep(4)


def test_budget_denial_prevents_the_vision_request(active,book,tmp_path):
    from src.visual_quality import VisualQualityEvaluator
    from tests.test_performance import FakeOllama,picture
    book.policy['operation_limits']['output_tokens']=0
    client=FakeOllama()
    evaluator=VisualQualityEvaluator(client=client,cache_dir=tmp_path/'vision')
    with pytest.raises(FinancialStop,match='output_tokens'):
        evaluator.evaluate(picture(tmp_path/'p.jpg'),'line','query')
    assert client.chats==[] and evaluator.stats['model_calls']==0
    assert evaluator.release() is False


def test_http_retries_are_metered_and_bounded(active,book,monkeypatch):
    import requests
    from requests.adapters import HTTPAdapter
    calls=[]
    def response(*args,**kwargs):
        calls.append(1)
        result=requests.Response()
        result.status_code=503
        result._content=b'error'
        result._content_consumed=True
        result.url='https://commons.wikimedia.org/w/api.php'
        result.request=args[1]
        return result
    monkeypatch.setattr(HTTPAdapter,'send',response)
    monkeypatch.setattr(active.time,'sleep',lambda seconds:None)
    session=active.metered_session()
    assert session.get('https://commons.wikimedia.org/w/api.php').status_code==503
    assert len(calls)==book.policy['max_retries']+1
    with book.connect() as db:
        rows=db.execute('SELECT used_units FROM reservations').fetchall()
    assert sum(int(json.loads(r[0])['api_requests']) for r in rows)==4
    assert sum(int(json.loads(r[0]).get('retries',0)) for r in rows)==3


def test_operator_recovery_never_erases_uncertain_provider_charges(book):
    job,_=book.start_job('p','script')
    key=reserve(book,job=job)
    with book.transaction() as db:
        db.execute('UPDATE jobs SET pid=? WHERE id=?',(99999999,job))
    book.recover_job(job,actor='operator',reason='worker was lost')
    assert event(book,key)['status']=='uncertain' and event(book,key)['reserved']==200000


def test_live_job_cannot_be_recovered_or_replaced(book):
    job,_=book.start_job('p','script')
    with pytest.raises(FinancialStop,match='still alive'):
        book.recover_job(job,actor='operator',reason='test')


def test_paid_generation_needs_a_production_specific_admin_grant(book):
    book.policy['premium_generation_enabled']=True
    book.policy['operation_limits']['image_generation_requests']=1
    book.policy['daily_limits']['image_generation_requests']=1
    book.policy['monthly_limits']['image_generation_requests']=1
    with pytest.raises(FinancialStop,match='administrative grant'):
        book.reserve('p','generation','test-api','image_generation',{},billing='external',premium_authorized=True)
    book.admin('resume',production='p',actor='operator',reason='test')
    book.admin('authorize-premium',production='p',actor='operator',reason='test',value=True)
    key=book.reserve('p','generation','test-api','image_generation',{},billing='external',premium_authorized=True)
    assert event(book,key)['reserved']==500000
    assert json.loads(event(book,key)['units'])['image_generation_requests']=='1'


def test_registry_versions_cannot_be_silently_overwritten(book):
    path=book.path.parent/'registry.json'
    data=json.loads(path.read_text())
    data['source']='changed quote, same version'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='increment its version'):
        Ledger(book.path,book.path.parent/'policy.json',path)


def test_reservations_are_atomic_across_processes(book):
    code='''import sys
from costs.ledger import Ledger,FinancialStop
book=Ledger(sys.argv[1],sys.argv[2],sys.argv[3])
try:
 book.reserve('p','script','test-api','llm',{'input_tokens':30,'output_tokens':30},billing='external')
 print('admitted')
except FinancialStop:
 print('denied')
'''
    procs=[subprocess.Popen([sys.executable,'-c',code,str(book.path),str(book.path.parent/'policy.json'),
                            str(book.path.parent/'registry.json')],cwd=ROOT,stdout=subprocess.PIPE,text=True) for _ in range(4)]
    outputs=[p.communicate(timeout=20)[0].strip() for p in procs]
    assert outputs.count('admitted')==1
    assert outputs.count('denied')==3


def test_cloud_projection_is_separate_from_local_resource_consumption(book):
    book.registry.data['cloud_worker'].update(usd_per_hour='0.36',billing_terms_verified=True)  # synthetic test quote
    key=book.reserve('p','render','local','stage',{'wall_seconds':100})
    book.settle(key,{'wall_seconds':100})
    report=production_report(book,'p',probe_outputs=False)
    assert report['actual_provider_reported_usd']=='0'
    assert report['estimated_operations_usd']=='0'
    assert report['estimated_cloud_execution_usd']=='0.01'
    assert report['planning_variable_cost_usd']=='0.01'
    assert report['total_production_cost_usd'] is None


def test_cloud_worker_requires_a_quote_before_starting_expensive_work(active,book,tmp_path,monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_EXECUTION_KIND','cloud')
    entered=[]
    with pytest.raises(FinancialStop,match='no configured price'):
        with active.stage(tmp_path,'render'):
            entered.append(True)
    assert entered==[]


def test_daily_execution_time_reservation_is_clamped_before_work(book):
    book.policy['daily_limits']['wall_seconds']=5
    job,seconds=book.start_job('p','render')
    assert seconds==5
    book.finish_job(job,'completed')


def test_fractional_stage_duration_does_not_falsely_exhaust_unchanged_limit(book):
    key=book.reserve('p','voice','local','stage',{'wall_seconds':'1060.360507'})
    book.settle(key,{'wall_seconds':'1060.360507'})
    job,seconds=book.start_job('p','render')
    assert seconds == 6139.639493
    reservation=book.reserve('p','render','local','stage',{'wall_seconds':seconds},job=job)
    assert event(book,reservation)['status']=='pending'
    assert production_report(book,'p',probe_outputs=False)['status']=='ready'
    book.settle(reservation,{'wall_seconds':seconds})
    book.finish_job(job,'completed')
    with pytest.raises(FinancialStop,match='cumulative'):
        book.start_job('p','render')


def test_stage_bound_honors_the_smaller_production_usage_allowance(book):
    book.policy['operation_limits']['wall_seconds']='10.000001'
    key=book.reserve('p','other','local','resource',{'wall_seconds':'3.123456'})
    book.settle(key,{'wall_seconds':'3.123456'})
    job,seconds=book.start_job('p','render')
    assert seconds==6.876545
    reservation=book.reserve('p','render','local','stage',{'wall_seconds':seconds},job=job)
    book.settle(reservation,{'wall_seconds':seconds})
    book.finish_job(job,'completed')


def test_fractional_daily_allowance_does_not_round_above_cap(book):
    book.policy['daily_limits']['wall_seconds']='5.000001'
    key=book.reserve('p','old','local','stage',{'wall_seconds':'1.234567'})
    book.settle(key,{'wall_seconds':'1.234567'},failed=True)
    job,seconds=book.start_job('p','render')
    assert seconds==3.765434
    reservation=book.reserve('p','render','local','stage',{'wall_seconds':seconds},job=job)
    book.settle(reservation,{'wall_seconds':seconds})
    book.finish_job(job,'completed')


def test_request_quota_cannot_be_evaded_with_missing_units(book):
    book.policy['operation_limits']['vision_requests']=0
    with pytest.raises(FinancialStop,match='vision_requests'):
        book.reserve('p','visuals','ollama','vision',{})


def test_reports_keep_external_tokens_out_of_local_resource_totals(book):
    key=reserve(book)
    book.settle(key,{'input_tokens':10,'output_tokens':10})
    report=production_report(book,'p',probe_outputs=False)
    assert report['usage_totals']['input_tokens']=='10'
    assert 'input_tokens' not in report['local_execution_resource_consumption']
    assert report['usage_by_operation_kind']['llm']['usage']['output_tokens']=='10'


def test_premium_grant_without_enabled_policy_is_not_enough(book):
    book.admin('authorize-premium',production='p',actor='operator',reason='test',value=True)
    with pytest.raises(FinancialStop,match='not authorized'):
        book.reserve('p','generation','test-api','image_generation',{},billing='external',premium_authorized=True)


def test_duplicate_rate_dimensions_are_rejected(tmp_path):
    data=json.loads((ROOT/'config/pricing.v1.json').read_text())
    row=dict(provider='x',kind='llm',metric='input_tokens',usd_per_unit='0.01',effective_date='2026-12-10',source='synthetic test')
    data['rates']=[row,row]
    path=tmp_path/'bad.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='duplicate'):
        Registry(path)


def test_unpriced_nonpremium_network_operations_fail_closed_on_cloud(book,monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_EXECUTION_KIND','cloud')
    with pytest.raises(FinancialStop,match='no configured price'):
        book.reserve('p','visuals','wikimedia','external_api',{'api_requests':1},billing='nonpremium')


def test_uncertain_no_charge_claim_requires_evidence(book):
    key=reserve(book)
    book.settle(key,failed=True)
    with pytest.raises(ValueError,match='evidence'):
        book.settle(key,failed=True,confirmed_no_charge=True)
    assert event(book,key)['status']=='uncertain'


def test_unmeasured_pending_stage_duration_is_not_presented_as_measured(book):
    book.reserve('p','render','local','stage',{'wall_seconds':100})
    report=production_report(book,'p',probe_outputs=False)
    assert report['production_duration_seconds'] is None
    assert report['coverage_complete'] is False
    assert len(report['outstanding_operations'])==1


def test_post_execution_measurements_cannot_bypass_paid_admission(active):
    with pytest.raises(ValueError,match='use operation'):
        active.record_usage('image_generation',{'image_generation_requests':1},provider='premium-model')


def test_paid_response_is_cached_before_post_response_overrun_stops_job(active,book,tmp_path):
    from src.visual_quality import VisualQualityEvaluator
    from tests.test_performance import VERDICT,picture
    from types import SimpleNamespace
    class Client:
        def chat(self,**kwargs):
            return SimpleNamespace(prompt_eval_count=5000,eval_count=10,
                                   message=SimpleNamespace(content=json.dumps(VERDICT)))
    evaluator=VisualQualityEvaluator(client=Client(),cache_dir=tmp_path/'vision')
    path=picture(tmp_path/'p.jpg')
    with pytest.raises(FinancialStop,match='exceeded'):
        evaluator.evaluate(path,'line','query')
    assert len(list((tmp_path/'vision').rglob('*.json')))==1


def test_cloud_billing_minimum_and_quantum_are_included_before_admission(book):
    book.registry.data['cloud_worker'].update(usd_per_hour='3.60',billing_terms_verified=True,
        billing_quantum_seconds=60,minimum_billable_seconds=60)
    assert book.registry.cloud_quote(1)==60000
    assert book.registry.cloud_quote(61)==120000


def test_cloud_quote_cannot_assume_unverified_billing_terms(book):
    book.registry.data['cloud_worker']['usd_per_hour']='0.36'
    with pytest.raises(ValueError,match='verified'):
        book.registry.cloud_quote(10)


def test_provider_reported_zero_tokens_are_not_replaced_by_an_estimate():
    from costs.runtime import token_usage
    from types import SimpleNamespace
    units,basis=token_usage(SimpleNamespace(prompt_eval_count=0,eval_count=0),4096,512)
    assert units=={'input_tokens':0,'output_tokens':0}
    assert set(basis.values())=={'provider_reported'}


def test_paid_ai_configuration_cannot_use_nonpremium_bypass(monkeypatch):
    from costs.runtime import ai_billing
    monkeypatch.setenv('GILDED_ECHO_AI_BILLING','nonpremium')
    with pytest.raises(ValueError,match='local or external'):
        ai_billing()


def test_production_cli_stops_before_work_preserves_outputs_and_writes_report(tmp_path):
    policy=json.loads((ROOT/'config/financial_policy.v1.json').read_text())
    policy['operation_limits']['production_starts']=0
    policy_path=tmp_path/'deny.json'
    policy_path.write_text(json.dumps(policy))
    script=tmp_path/'script.json'
    script.write_text(json.dumps({'slug':'budget-stopped','title':'Stopped','chapters':[],'shorts':[]}))
    output=tmp_path/'output'/'budget-stopped'
    (output/'render').mkdir(parents=True)
    complete=output/'render'/'committed.mp4'
    complete.write_bytes(b'previous completed work')
    env=dict(os.environ,GILDED_ECHO_FINANCE_DB=str(tmp_path/'ledger.sqlite3'),
             GILDED_ECHO_FINANCIAL_POLICY=str(policy_path),GILDED_ECHO_PRICING_REGISTRY=str(ROOT/'config/pricing.v1.json'),
             GILDED_ECHO_OUTPUT_ROOT=str(tmp_path/'output'))
    result=subprocess.run([sys.executable,str(ROOT/'studio.py'),str(script),'score'],env=env,cwd=ROOT,
                          capture_output=True,text=True,timeout=30)
    assert result.returncode!=0
    assert 'production_starts' in result.stderr
    assert complete.read_bytes()==b'previous completed work'
    assert not (output/'score.wav').exists()
    report=json.loads((output/'cost_report.json').read_text())
    assert report['financial_state']=='blocked'
    assert 'production_starts' in report['last_financial_stop']['reason']

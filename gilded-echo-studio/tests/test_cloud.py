"""Offline control/worker/storage tests; no cloud account, GPU or paid API needed."""
from dataclasses import replace
import concurrent.futures
import io
import json
import os
from pathlib import Path
import socket
import time

import pytest

from production.contracts import (AuthorizationError,Conflict,NeedsApproval,Principal,ProductionRequest,
                                  StageSpec,StageResult,State,StopRequested,RetryableError,validate_script)
from production.control import ControlPlane,TokenAuthenticator
from production.jobs import JobStore
from production.storage import ArtifactStore,LocalStorage,S3Storage,relative_key,checksum
from production.worker import Worker,WorkerConfig

SCRIPT={'title':'Test documentary','chapters':[{'title':'Opening','beats':[{'text':'This is a test.','visual':{'graphic':{'type':'statement','text':'Test'}}}]}]}


@pytest.fixture
def setup(tmp_path):
    jobs=JobStore(tmp_path/'jobs.sqlite3')
    storage=ArtifactStore(tmp_path/'artifacts.sqlite3',LocalStorage(tmp_path/'objects',b'x'*32))
    service=ControlPlane(jobs,storage,providers={'fake':{'first','second'}})
    principal=Principal('tenant','operator',frozenset({'admin'}))
    project=service.create_project(principal,'Test project')
    request=ProductionRequest(project,SCRIPT,[StageSpec('first','fake'),StageSpec('second','fake')])
    return jobs,storage,service,principal,request


def submit(setup,request=None):
    jobs,storage,service,principal,default=setup
    return service.create_production(principal,request or default)['id']


def test_pending_and_queued_are_durable(setup):
    jobs,_,_,principal,request=setup
    key=jobs.create(principal.tenant_id,request)
    assert JobStore(jobs.path).get(key)['state']=='pending'
    jobs.enqueue(key)
    assert JobStore(jobs.path).get(key)['state']=='queued'


def test_creation_is_idempotent_and_different_payload_conflicts(setup):
    jobs,_,service,principal,request=setup
    a=service.create_production(principal,request,'client-request')
    assert service.create_production(principal,request,'client-request')['id']==a['id']
    with pytest.raises(Conflict):
        service.create_production(principal,replace(request,profile='eco'),'client-request')


def test_control_rejects_cross_tenant_access_for_all_operations(setup,tmp_path):
    _,_,service,_,_=setup
    key=submit(setup)
    other=Principal('other','intruder',frozenset({'admin'}))
    for operation in (lambda:service.retrieve(other,key),lambda:service.cancel(other,key),
                      lambda:service.progress(other,key),lambda:service.artifacts_list(other,key),
                      lambda:service.cost_report(other,key),lambda:service.resume(other,key)):
        with pytest.raises((KeyError,PermissionError)):
            operation()
    assert service.list_productions(other)==[]


def test_scope_checks_and_authentication(setup):
    _,_,service,_,_=setup
    reader=Principal('tenant','reader',frozenset({'production:read'}))
    with pytest.raises(AuthorizationError):
        service.create_project(reader,'Denied')
    auth=TokenAuthenticator({'a'*32:reader})
    assert auth.authenticate('a'*32)==reader
    with pytest.raises(AuthorizationError):
        auth.authenticate('wrong')


@pytest.mark.parametrize('patch',[{'music':['/etc/passwd']},{'photo':'/tmp/x'},
    {'topic_terms':'(a+)+$'},{'short_poster':'../../x'}, {'series':'../../secret'}])
def test_untrusted_paths_and_regexes_are_rejected(patch):
    with pytest.raises(ValueError):
        validate_script(dict(SCRIPT,**patch))


def test_new_job_cannot_disable_final_approval_or_exceed_entitlement(setup):
    _,_,service,principal,request=setup
    for change in ({'final_approval_required':False},{'budget_usd':'5'}):
        with pytest.raises(AuthorizationError):
            service.create_production(principal,replace(request,**change))


def test_claim_is_atomic_and_resource_specific(setup):
    jobs,*_=setup
    key=submit(setup)
    assert jobs.claim('gpu-only','node',['gpu'],['gpu']) is None
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda i:jobs.claim(str(i),'node',['local'],['cpu']),range(8)))
    assert sum(row is not None for row in rows)==1
    assert jobs.get(key)['state']=='running'


def test_cancel_is_requested_then_acknowledged_by_worker(setup):
    jobs,_,service,principal,_=setup
    key=submit(setup)
    claimed=jobs.claim('worker','node',['local'],['cpu'])
    response=service.cancel(principal,key)
    assert response['state']=='running' and response['desired']=='cancelled'
    assert jobs.heartbeat(key,'worker',claimed['fence'])=='cancelled'
    jobs.release(key,'worker',claimed['fence'],'completed')
    assert jobs.get(key)['state']=='cancelled'


def test_old_lease_cannot_commit_after_resume(setup):
    jobs,_,service,principal,_=setup
    key=submit(setup)
    claimed=jobs.claim('worker','node',['local'],['cpu'])
    jobs.release(key,'worker',claimed['fence'],'paused')
    service.resume(principal,key)
    with pytest.raises(Conflict):
        jobs.stage_progress(key,'worker',claimed['fence'],0,0.5)


def test_lease_expiry_never_blindly_requeues_a_live_owner(setup):
    jobs,*_=setup
    key=submit(setup)
    jobs.claim('worker',socket.gethostname(),['local'],['cpu'])
    with jobs.transaction() as db:
        db.execute('UPDATE jobs SET lease_until=? WHERE id=?',(time.time()-1,key))
    assert jobs.recover_expired(socket.gethostname())==[]
    assert jobs.get(key)['state']=='running'


def test_dead_owner_requires_approval_before_retry(setup):
    jobs,*_=setup
    key=submit(setup)
    jobs.claim('worker',socket.gethostname(),['local'],['cpu'])
    with jobs.transaction() as db:
        db.execute('UPDATE jobs SET owner_pid=?,lease_until=? WHERE id=?',(99999999,time.time()-1,key))
    assert jobs.recover_expired(socket.gethostname())==[key]
    assert jobs.get(key)['state']=='awaiting_approval'
    with pytest.raises(Conflict):
        jobs.resume(key,'tenant')


def test_remote_process_ids_are_not_interpreted_as_local_owners(setup):
    jobs,*_=setup
    key=submit(setup)
    jobs.claim('worker','different-node',['local'],['cpu'])
    with jobs.transaction() as db:
        db.execute('UPDATE jobs SET owner_pid=?,lease_until=? WHERE id=?',(99999999,time.time()-1,key))
    assert jobs.recover_expired(socket.gethostname())==[]


class FakeProvider:
    def __init__(self,fail=None):
        self.calls=[]
        self.fail=fail
    def execute(self,context):
        self.calls.append(context.stage.name)
        context.check_control()
        if self.fail:
            self.fail(context)
        path=context.production_root/(context.stage.name+'.txt')
        path.write_text('completed')
        return StageResult({'completed':context.stage.name},{'seconds':0.1})


def worker(setup,tmp_path,provider):
    jobs,storage,*_=setup
    return Worker(jobs,storage,WorkerConfig(tmp_path/'worker',tmp_path/'finance.sqlite3'),{'fake':provider})


def test_worker_commits_checkpoints_exits_and_requires_final_approval(setup,tmp_path):
    jobs,_,service,principal,_=setup
    key=submit(setup)
    provider=FakeProvider()
    assert worker(setup,tmp_path,provider).run()==1
    row=jobs.get(key)
    assert row['state']=='awaiting_approval' and row['progress']==1
    assert provider.calls==['first','second']
    assert all(stage['status']=='completed' for stage in row['stages'])
    assert not (tmp_path/'worker/workspaces'/key).exists()
    assert service.resume(principal,key,approved=True)['state']=='completed'


def test_resume_does_not_repeat_completed_stages(setup,tmp_path):
    jobs,_,service,principal,_=setup
    key=submit(setup)
    def pause(context):
        if context.stage.name=='second':
            raise StopRequested('paused')
    provider=FakeProvider(pause)
    worker(setup,tmp_path,provider).run_once()
    assert jobs.get(key)['state']=='paused'
    assert jobs.get(key)['stages'][0]['status']=='completed'
    provider.fail=None
    service.resume(principal,key)
    worker(setup,tmp_path,provider).run_once()
    assert provider.calls==['first','second','second']
    assert jobs.get(key)['state']=='awaiting_approval'


def test_stage_approval_gate_does_not_start_provider(setup,tmp_path):
    jobs,_,service,principal,request=setup
    key=submit(setup,replace(request,stages=[StageSpec('first','fake',approval_before=True)]))
    provider=FakeProvider()
    worker(setup,tmp_path,provider).run_once()
    assert provider.calls==[] and jobs.get(key)['state']=='awaiting_approval'
    service.resume(principal,key,approved=True)
    worker(setup,tmp_path,provider).run_once()
    assert provider.calls==['first']


def test_failed_stage_records_error_and_preserves_completed_artifacts(setup,tmp_path):
    jobs,storage,*_=setup
    key=submit(setup)
    def fail(context):
        if context.stage.name=='second':
            raise RuntimeError('sensitive internal filesystem path')
    worker(setup,tmp_path,FakeProvider(fail)).run_once()
    row=jobs.get(key)
    assert row['state']=='failed'
    assert 'sensitive' not in row['error']
    assert any(a['name']=='production/first.txt' for a in storage.list('tenant',key))


@pytest.mark.parametrize('key',['/absolute','../escape','a/../escape','a//b','a\\b','%2e%2e/escape'])
def test_storage_keys_reject_traversal(key):
    with pytest.raises(ValueError):
        relative_key(key)


def test_storage_checksum_tenant_isolation_and_expiry(tmp_path):
    source=tmp_path/'file'
    source.write_bytes(b'video bytes')
    storage=ArtifactStore(tmp_path/'artifacts.db',LocalStorage(tmp_path/'objects',b'x'*32))
    row=storage.put('tenant','job','movie.mp4',source)
    with pytest.raises(KeyError):
        storage.get(row['id'],'other','job')
    restored=storage.materialize(row['id'],'tenant','job',tmp_path/'download')
    assert restored.read_bytes()==b'video bytes' and checksum(restored)==row['sha256']
    assert storage.purge_expired('tenant',now=time.time()+40*86400)==[row['id']]
    with pytest.raises(KeyError):
        storage.get(row['id'],'tenant','job')


def test_local_storage_rejects_symlink_escape(tmp_path):
    storage=LocalStorage(tmp_path/'objects')
    outside=tmp_path/'outside'
    outside.mkdir()
    (storage.root/'escape').symlink_to(outside)
    with pytest.raises(PermissionError):
        storage.get('escape/secret',tmp_path/'download')


def test_storage_quota_includes_concurrent_uploads(tmp_path):
    source=tmp_path/'data'
    source.write_bytes(b'x'*60)
    storage=ArtifactStore(tmp_path/'catalog.db',LocalStorage(tmp_path/'objects'),default_quota_bytes=100)
    def upload(i):
        try:
            storage.put('tenant','job',str(i),source)
            return True
        except PermissionError:
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(upload,range(4)))==1


def test_failed_upload_retains_quota_and_previous_good_artifact(tmp_path):
    class Broken(LocalStorage):
        fail=False
        def put(self,*args):
            if self.fail:
                raise OSError('network outcome uncertain')
            return super().put(*args)
    source=tmp_path/'data';source.write_bytes(b'old')
    backend=Broken(tmp_path/'objects')
    store=ArtifactStore(tmp_path/'catalog.db',backend)
    old=store.put('tenant','job','movie',source)
    source.write_bytes(b'new')
    backend.fail=True
    with pytest.raises(OSError):
        store.put('tenant','job','movie',source)
    assert store.list('tenant','job')[0]['id']==old['id']
    with store.transaction() as db:
        assert db.execute("SELECT count(*) FROM artifacts WHERE status='uncertain'").fetchone()[0]==1


def test_signed_local_download_tokens_expire_and_detect_tampering(tmp_path,monkeypatch):
    backend=LocalStorage(tmp_path/'objects',b'x'*32)
    token=backend.signed_get('tenants/t/file',expires=10)
    assert backend.verify_token(token)=='tenants/t/file'
    with pytest.raises(PermissionError):
        backend.verify_token(token+'x')
    monkeypatch.setattr(time,'time',lambda:99999999999)
    with pytest.raises(PermissionError):
        backend.verify_token(token)


def test_s3_adapter_is_testable_without_boto_or_cloud(tmp_path):
    class Client:
        def put_object(self,**kw):
            self.data=kw['Body'].read();self.metadata=kw['Metadata']
        def head_object(self,**kw):
            return {'ContentLength':len(self.data),'Metadata':self.metadata}
        def get_object(self,**kw):
            return {'Body':io.BytesIO(self.data)}
        def generate_presigned_url(self,*args,**kwargs):
            return 'signed-test-url'
    client=Client();backend=S3Storage('private-bucket',client)
    source=tmp_path/'source';source.write_bytes(b'abc')
    backend.put('tenants/t/objects/x',source,{'sha256':checksum(source)})
    backend.get('tenants/t/objects/x',tmp_path/'download')
    assert (tmp_path/'download').read_bytes()==b'abc'
    assert backend.signed_get('tenants/t/objects/x')=='signed-test-url'


def test_fastapi_routes_use_injected_auth_and_tenant_scopes(setup):
    pytest.importorskip('fastapi')
    from fastapi.testclient import TestClient
    from production.api import create_app
    _,_,service,principal,request=setup
    auth=TokenAuthenticator({'a'*32:principal,'b'*32:Principal('other','other',frozenset({'admin'}))})
    client=TestClient(create_app(service,auth))
    assert client.get('/productions').status_code==401
    headers={'Authorization':'Bearer '+'a'*32}
    project=client.post('/projects',headers=headers,json={'name':'HTTP project'})
    assert project.status_code==201
    payload={'project_id':project.json()['project_id'],'script':SCRIPT,
             'stages':[{'name':'first','provider':'fake'}]}
    response=client.post('/productions',headers=headers,json=payload)
    assert response.status_code==202
    key=response.json()['id']
    assert client.get('/productions/'+key+'/progress',headers=headers).status_code==200
    assert client.get('/productions/'+key,headers={'Authorization':'Bearer '+'b'*32}).status_code==404
    assert client.post('/productions/'+key+'/cancel',headers=headers).json()['state']=='cancelled'
    assert 'owner_pid' not in client.get('/productions/'+key,headers=headers).json()


def test_api_rejects_oversized_bodies_before_job_admission(setup):
    pytest.importorskip('fastapi')
    from fastapi.testclient import TestClient
    from production.api import create_app
    _,_,service,principal,_=setup
    client=TestClient(create_app(service,TokenAuthenticator({'a'*32:principal})))
    response=client.post('/productions',headers={'Authorization':'Bearer '+'a'*32},content=b'x'*2_100_001)
    assert response.status_code==413


def test_portable_paths_roundtrip_across_worker_roots(tmp_path):
    from production.portability import transform
    first,second=tmp_path/'first',tmp_path/'second'
    (first/'production/visuals').mkdir(parents=True)
    original={'local_path':str(first/'production/visuals/image.jpg'),'source':'https://example.org/source',
              'graphic':{'photo':str(first/'production/visuals/image.jpg')}}
    portable=transform(original,first)
    assert portable['local_path']=='artifact://production/visuals/image.jpg'
    restored=transform(portable,second,materialize=True)
    assert restored['local_path']==str(second/'production/visuals/image.jpg')
    assert restored['source']==original['source']
    with pytest.raises(ValueError):
        transform({'photo':'/etc/passwd'},first)


def test_old_object_versions_can_be_garbage_collected(tmp_path):
    source=tmp_path/'data';source.write_bytes(b'old')
    backend=LocalStorage(tmp_path/'objects')
    store=ArtifactStore(tmp_path/'catalog.db',backend)
    first=store.put('tenant','job','movie',source)
    source.write_bytes(b'new')
    second=store.put('tenant','job','movie',source)
    removed=store.garbage_collect('tenant','job',min_age_seconds=0)
    assert removed==[first['object_key']]
    assert backend._path(second['object_key']).exists()


def test_uncertain_upload_cleanup_is_audited_and_releases_only_its_hold(tmp_path):
    class Broken(LocalStorage):
        def put(self,*args):
            super().put(*args)
            raise OSError('response lost')
    source=tmp_path/'data';source.write_bytes(b'content')
    store=ArtifactStore(tmp_path/'catalog.db',Broken(tmp_path/'objects'))
    with pytest.raises(OSError):
        store.put('tenant','job','file',source)
    with store.transaction() as db:
        key=db.execute("SELECT id FROM artifacts WHERE status='uncertain'").fetchone()[0]
    store.reconcile_uncertain_upload(key,'tenant',actor='operator',reason='Confirmed no published artifact')
    with store.transaction() as db:
        assert db.execute('SELECT count(*) FROM artifacts').fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM storage_audit').fetchone()[0]==1


def test_idle_worker_exits_without_provisioning_resources(setup,tmp_path):
    provider=FakeProvider()
    assert worker(setup,tmp_path,provider).run(idle_seconds=0,max_jobs=1)==0
    assert provider.calls==[]


def test_retry_safety_requires_explicit_provider_classification(setup,tmp_path):
    jobs,*_=setup
    key=submit(setup)
    def retry(context):
        raise RetryableError('confirmed safe transient failure')
    provider=FakeProvider(retry)
    worker(setup,tmp_path,provider).run_once()
    assert jobs.get(key)['state']=='queued'
    assert jobs.get(key)['stages'][0]['attempts']==1
    assert any(event['kind']=='stage_failed' for event in jobs.events(key))


@pytest.fixture
def financial_book(tmp_path,monkeypatch):
    from costs.ledger import Ledger
    from costs import runtime
    root=Path(__file__).resolve().parents[1]
    pricing=json.loads((root/'config/pricing.v1.json').read_text())
    pricing['rates']=[{'provider':'test-api','kind':'llm','metric':metric,'usd_per_unit':'0.01',
        'effective_date':'2026-12-10','source':'Synthetic offline test tariff'} for metric in ('input_tokens','output_tokens')]
    price=tmp_path/'prices.json';price.write_text(json.dumps(pricing))
    book=Ledger(tmp_path/'finance.sqlite3',registry_path=price)
    book.register('test-job',tmp_path/'production','tenant')
    monkeypatch.setattr(runtime,'ledger',lambda:book)
    monkeypatch.setenv('GILDED_ECHO_FINANCE_PRODUCTION','test-job')
    monkeypatch.setenv('GILDED_ECHO_FINANCE_STAGE','script')
    monkeypatch.delenv('GILDED_ECHO_FINANCE_JOB',raising=False)
    return book


def test_hosted_inference_resumes_by_receipt_without_duplicate_paid_submission(financial_book,tmp_path):
    from production.providers import HostedInference,InferenceTransport
    from production.contracts import StageContext
    class Transport(InferenceTransport):
        calls=0
        resolved=False
        def submit(self,request,idempotency_key,limits):
            self.calls+=1
            raise ConnectionError('response lost after request submission')
        def lookup(self,idempotency_key):
            return {'id':'synthetic-receipt','output':{'text':'Recovered output'},
                    'usage':{'input_tokens':2,'output_tokens':3},'cost_usd':'0.05'} if self.resolved else None
    transport=Transport()
    adapter=HostedInference('test-api','llm',transport)
    context=StageContext('test-job','tenant',tmp_path,tmp_path/'production',tmp_path/'script.json',
                         StageSpec('script','hosted'),{},lambda:None,lambda x:None)
    request,bounds={'prompt':'test'},{'input_tokens':10,'output_tokens':10}
    with pytest.raises(ConnectionError):
        adapter.run(context,request,bounds)
    with pytest.raises(NeedsApproval):
        adapter.run(context,request,bounds)
    assert transport.calls==1
    transport.resolved=True
    assert adapter.run(context,request,bounds)=={'text':'Recovered output'}
    assert adapter.run(context,request,bounds)=={'text':'Recovered output'}
    assert transport.calls==1
    with financial_book.connect() as db:
        assert db.execute("SELECT count(*) FROM reservations WHERE kind='llm'").fetchone()[0]==1
        assert db.execute("SELECT actual FROM reservations WHERE kind='llm'").fetchone()[0]==50000


def test_unconfigured_hosted_inference_cannot_make_a_request(tmp_path,monkeypatch):
    from production.providers import HostedInference,InferenceTransport
    from production.contracts import StageContext
    monkeypatch.delenv('GILDED_ECHO_FINANCE_PRODUCTION',raising=False)
    class Transport(InferenceTransport):
        def submit(self,*args):
            pytest.fail('paid transport must not be called')
    context=StageContext('test-job','tenant',tmp_path,tmp_path/'production',tmp_path/'script.json',
                         StageSpec('script','hosted'),{},lambda:None,lambda x:None)
    with pytest.raises(PermissionError):
        HostedInference('test-api','llm',Transport()).run(context,{}, {'input_tokens':10,'output_tokens':10})


def test_subprocess_cancellation_terminates_only_its_own_process(tmp_path):
    import subprocess,sys
    from production.execution import LocalExecution
    stranger=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
    started=time.monotonic()
    def cancel():
        if time.monotonic()-started>0.2:
            raise StopRequested('cancelled')
    try:
        with pytest.raises(StopRequested):
            LocalExecution().run([sys.executable,'-c','import time; time.sleep(30)'],environment=os.environ.copy(),
                cwd=tmp_path,timeout=10,check_control=cancel,progress=lambda x:None,log_path=tmp_path/'log',on_start=lambda *a:None)
        assert stranger.poll() is None
    finally:
        stranger.terminate();stranger.wait(timeout=5)


def test_subprocess_exit_and_timeout_are_bounded(tmp_path):
    import sys
    from production.execution import LocalExecution
    options=dict(environment=os.environ.copy(),cwd=tmp_path,check_control=lambda:None,progress=lambda x:None,
                 log_path=tmp_path/'log',on_start=lambda *a:None)
    assert LocalExecution().run([sys.executable,'-c','print("done")'],timeout=10,**options)==0
    with pytest.raises(TimeoutError):
        LocalExecution().run([sys.executable,'-c','import time; time.sleep(30)'],timeout=0.1,**options)


def test_failed_checkpoint_is_not_uploaded_twice_and_scratch_is_retained(setup,tmp_path,monkeypatch):
    jobs,*_=setup
    key=submit(setup)
    execution=worker(setup,tmp_path,FakeProvider())
    calls=[]
    def fail(*args):
        calls.append(1)
        raise OSError('checkpoint outcome uncertain')
    monkeypatch.setattr(execution,'_checkpoint',fail)
    execution.run_once()
    assert len(calls)==1
    assert jobs.get(key)['state']=='awaiting_approval'
    assert (tmp_path/'worker/workspaces'/key/'production/first.txt').exists()


def test_subscription_management_requires_platform_authority_and_is_durable(setup):
    from production.control import StoredSubscriptions
    jobs,storage,*_=setup
    subscriptions=StoredSubscriptions(jobs)
    customer=Principal('customer','customer',frozenset({'production:create','production:read','project:write'}))
    with pytest.raises(AuthorizationError):
        subscriptions.update(customer,'customer',active=True,reason='not a platform administrator')
    with pytest.raises(AuthorizationError):
        subscriptions.authorize(customer,'1',['voice'])
    operator=Principal('platform','operator',frozenset({'platform:admin'}))
    subscriptions.update(operator,'customer',active=True,reason='Test entitlement')
    StoredSubscriptions(JobStore(jobs.path)).authorize(customer,'1',['voice'])
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) FROM control_audit').fetchone()[0]==1


def test_monthly_subscription_admission_is_atomic_and_idempotent(setup):
    from production.control import StoredSubscriptions
    jobs,storage,*_=setup
    subscriptions=StoredSubscriptions(jobs)
    operator=Principal('platform','operator',frozenset({'platform:admin'}))
    subscriptions.update(operator,'customer',active=True,monthly_productions=1,reason='Test')
    customer=Principal('customer','customer',frozenset({'production:create','production:read','project:write','production:cancel','production:resume'}))
    service=ControlPlane(jobs,storage,subscriptions,providers={'fake':{'first'}})
    project=service.create_project(customer,'Customer project')
    request=ProductionRequest(project,SCRIPT,[StageSpec('first','fake')])
    first=service.create_production(customer,request,'once')
    assert service.create_production(customer,request,'once')['id']==first['id']
    with pytest.raises(AuthorizationError,match='monthly'):
        service.create_production(customer,request,'twice')
    subscriptions.update(operator,'customer',active=False,reason='Test suspension')
    service.cancel(customer,first['id'])
    with pytest.raises(AuthorizationError,match='active'):
        service.resume(customer,first['id'])


def test_storage_rejects_weak_signing_keys_and_insecure_remote_endpoints(tmp_path):
    with pytest.raises(ValueError,match='32 bytes'):
        LocalStorage(tmp_path/'objects',b'weak')
    with pytest.raises(ValueError,match='HTTPS'):
        S3Storage('bucket',client=object(),endpoint_url='http://remote.example.com')


def test_worker_invocation_cannot_idle_without_a_bound(setup,tmp_path):
    executor=worker(setup,tmp_path,FakeProvider())
    for idle in (float('nan'),float('inf'),301):
        with pytest.raises(ValueError):
            executor.run(idle_seconds=idle)


def test_resource_estimates_are_unpriced_until_actual_quotes_exist():
    from production.planning import infrastructure_estimate
    report=infrastructure_estimate(worker_hours='1',storage_gb='5',egress_gb='2')
    assert report['compute_usd'] is None and report['storage_usd'] is None and report['egress_usd'] is None
    assert report['complete'] is False


def test_thumbnail_options_cannot_read_worker_files(setup):
    jobs,storage,_,principal,request=setup
    service=ControlPlane(jobs,storage)
    bad=replace(request,stages=[StageSpec('thumbnail','thumbnail',options={'headline':'Title','image':'/secrets/private.png'})])
    with pytest.raises(ValueError,match='authorized input'):
        service.create_production(principal,bad)
    bad=replace(request,stages=[StageSpec('thumbnail','thumbnail',options={'headline':'Title','image':'input://../../private.png'})])
    with pytest.raises(ValueError):
        service.create_production(principal,bad)


def test_job_can_resume_in_a_different_scratch_root_without_resetting_budget(setup,tmp_path):
    jobs,artifacts,service,principal,request=setup
    request=replace(request,stages=[StageSpec('first','fake'),StageSpec('second','fake',approval_before=True)])
    key=submit(setup,request)
    provider=FakeProvider()
    shared_finance=tmp_path/'shared-finance.sqlite3'
    Worker(jobs,artifacts,WorkerConfig(tmp_path/'node-a',shared_finance),{'fake':provider}).run_once()
    service.resume(principal,key,approved=True)
    Worker(jobs,artifacts,WorkerConfig(tmp_path/'node-b',shared_finance),{'fake':provider}).run_once()
    assert provider.calls==['first','second']
    assert jobs.get(key)['state']=='awaiting_approval'
    from costs.ledger import Ledger
    book=Ledger(shared_finance)
    with book.connect() as db:
        assert db.execute('SELECT count(*) FROM productions').fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM audit WHERE action='relocate'").fetchone()[0]==1


def test_relocation_does_not_release_unresolved_paid_exposure(financial_book,tmp_path):
    key=financial_book.reserve('test-job','script','test-api','llm',{'input_tokens':10,'output_tokens':10},billing='external')
    from costs.ledger import FinancialStop
    with pytest.raises(FinancialStop,match='unresolved'):
        financial_book.relocate('test-job',tmp_path/'new',tenant='tenant',actor='worker',reason='test')


def test_worker_does_not_claim_a_stage_missing_its_provider_capability(setup):
    jobs,*_=setup
    key=submit(setup)
    assert jobs.claim('worker','node',['local'],['cpu'],capabilities={'fake':{'unsupported'}}) is None
    assert jobs.get(key)['state']=='queued'


def test_recovery_fails_closed_when_process_identity_cannot_be_inspected(setup,monkeypatch):
    import lifecycle
    jobs,*_=setup
    key=submit(setup)
    jobs.claim('worker',socket.gethostname(),['local'],['cpu'])
    with jobs.transaction() as db:
        db.execute('UPDATE jobs SET lease_until=? WHERE id=?',(time.time()-1,key))
    monkeypatch.setattr(lifecycle,'process_identity',lambda pid:None)
    assert jobs.recover_expired(socket.gethostname())==[]


def test_cloud_deployment_templates_are_inert_and_price_defaults_unconfigured():
    root=Path(__file__).resolve().parents[1]
    for filename in ('cpu-worker.job.template.yaml','gpu-worker.job.template.yaml'):
        data=(root/'deploy'/filename).read_text()
        assert 'suspend: true' in data and 'backoffLimit: 0' in data
        assert 'YOUR_VERIFIED' in data
    estimate=json.loads((root/'deploy/resource-estimate.json').read_text())
    assert estimate['verified_cloud_package_cost_usd'] is None


def test_production_configuration_is_available_without_worker_secrets(setup):
    _,_,service,principal,request=setup
    key=submit(setup)
    result=service.retrieve(principal,key)
    assert result['configuration']['script']['title']==SCRIPT['title']
    assert 'trusted_environment' not in json.dumps(result)

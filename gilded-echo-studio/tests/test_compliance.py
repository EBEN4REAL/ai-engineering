import copy
import datetime as dt
import json
import os
from pathlib import Path
import time

import pytest
from PIL import Image

from compliance.provenance import attach,atomic_json,checksum,digest,register_asset,retrieved,review_fingerprint
from compliance.registry import Registry,ComplianceStop,check_model,check_retrieval
from compliance.reports import build,build_safe,PublicationGate,load_policy
from compliance.reviews import Reviews
from production.contracts import Principal,ProductionRequest,StageSpec
from production.control import ControlPlane
from production.jobs import JobStore
from production.storage import ArtifactStore,LocalStorage


@pytest.fixture
def fixture(tmp_path):
    root=tmp_path/'media';root.mkdir()
    image=root/'visuals/assets/original.png';image.parent.mkdir(parents=True)
    Image.new('RGB',(32,32),(12,24,48)).save(image)
    pick={'id':'original-fixture','provider':'Graphic','kind':'graphic','license':'original','artist':'Fixture',
          'title':'Original test graphic','source':'','local_path':str(image)}
    attach(pick,image)
    atomic_json(root/'visuals/picks.json',{'0':pick})
    (root/'production.mp4').write_bytes(b'synthetic export fixture - not an encoded video')
    script={'title':'Original infrastructure fixture','chapters':[{'beats':[{'text':'Original infrastructure fixture.'}]}]}
    # This registry is exclusively a synthetic unit-test licence policy, never a real approval.
    data=copy.deepcopy(Registry().data)
    row=data['providers']['programmatic'];row['approval_status']='approved'
    row['permissions']={k:'permitted' for k in row['permissions']}
    path=tmp_path/'fixture-registry.json';atomic_json(path,data)
    registry=Registry(path)
    runtime=[{'kind':'render_environment','name':'synthetic-renderer','provider_id':'programmatic','revision':'fixture-only'}]
    atomic_json(root/'.gilded_echo/runtime_licenses.json',runtime)
    return root,script,registry,pick,runtime


def clear_fixture(fixture,production_id='fixture'):
    root,script,registry,_,runtime=fixture
    report=build(script,root,production_id,registry=registry)
    book=Reviews(root)
    def approve(scope,fp,representation=None):
        book.record(scope,fp,'commercial_saas',actor='synthetic-test-operator',reason='Synthetic automated test; no actual legal approval',
            evidence=['fixture-only'],expires=time.time()+3600,representation=representation)
    approve('originals',report['originals_review_fingerprint'],'programmatic')
    approve('research',report['research_review_fingerprint'])
    approve('disclosure',report['ai_disclosure_recommendations']['review_fingerprint'])
    for row in runtime:approve('runtime:'+row['kind']+':'+row['name'],digest(row))
    return build(script,root,production_id,registry=registry)


def service_for(fixture,tmp_path):
    root,script,registry,*_=fixture
    jobs=JobStore(tmp_path/'jobs.sqlite3')
    artifacts=ArtifactStore(tmp_path/'artifacts.sqlite3',LocalStorage(tmp_path/'objects',b'x'*32))
    service=ControlPlane(jobs,artifacts,providers={'fake':{'render'}},publication_gate=PublicationGate(artifacts,registry))
    principal=Principal('tenant','operator',frozenset({'admin'}))
    project=service.create_project(principal,'Fixture')
    key=service.create_production(principal,ProductionRequest(project,script,[StageSpec('render','fake')]))['id']
    with jobs.transaction() as db:
        db.execute("UPDATE stages SET status='completed',progress=1 WHERE job=?",(key,))
        db.execute("UPDATE jobs SET state='awaiting_approval' WHERE id=?",(key,))
    return jobs,artifacts,service,principal,key


def publish_fixture(root,artifacts,key):
    for name in ('compliance_report.md','content_provenance.json','compliance_report.json'):
        artifacts.put('tenant',key,'production/'+name,root/name,kind='report')
    return artifacts.put('tenant',key,'production/production.mp4',root/'production.mp4',kind='deliverable')


def test_initial_registry_is_conservative_and_distinguishes_weight_licences():
    registry=Registry()
    assert registry.get('qwen25vl-3b')['permissions']['commercial_saas']=='prohibited'
    assert registry.get('qwen3-8b')['license']=='Apache-2.0'
    assert registry.get('gemma3-4b')['license']=='Gemma Terms of Use'
    assert registry.get('kokoro-voice-bm_george')['approval_status']=='restricted'
    assert registry.get('kokoro-voice-bm_george')['permissions']['commercial_content']=='conditional'
    assert registry.get('kokoro-voice-bm_george')['permissions']['commercial_saas']=='unknown'
    assert registry.get('pixabay')['permissions']['commercial_saas']=='unknown'
    assert registry.get('nonexistent-vendor')['approval_status']=='pending_review'
    assert registry.get('pixabay')['rate_limits']['cache_min_seconds']==86400


def test_unknown_and_prohibited_providers_cannot_be_approved_by_a_receipt():
    registry=Registry()
    assert registry.issues('qwen25vl-3b',reviewed=True)
    assert registry.issues('pixabay',reviewed=True)
    assert registry.issues('unregistered',reviewed=True)


def test_provider_registry_validation_rejects_undocumented_automatic_approval(tmp_path):
    data=copy.deepcopy(Registry().data)
    data['providers']['programmatic'].update(approval_status='approved',verification_date=None)
    file=tmp_path/'bad.json';atomic_json(file,data)
    with pytest.raises(ValueError):Registry(file)


def test_research_model_is_stopped_before_commercial_inference(monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_COMPLIANCE_CONTEXT','commercial_saas')
    with pytest.raises(ComplianceStop):check_model('qwen2.5vl:3b')
    with pytest.raises(ComplianceStop):check_model('unknown-model:latest')
    with pytest.raises(ComplianceStop):check_retrieval('Pixabay')
    with pytest.raises(ComplianceStop):check_retrieval('Openverse')


def test_conditional_model_needs_exact_current_provider_review(fixture,monkeypatch):
    root,*_=fixture
    monkeypatch.setenv('GILDED_ECHO_COMPLIANCE_CONTEXT','commercial_saas')
    monkeypatch.setenv('GILDED_ECHO_RUN_DIR',str(root))
    monkeypatch.setattr('compliance.artifacts.issues',lambda row:[])  # synthetic terms test; no local model required
    with pytest.raises(ComplianceStop):check_model('gemma3:4b')
    registry=Registry()
    Reviews(root).record('provider:gemma3-4b',registry.fingerprint('gemma3-4b'),'commercial_saas',actor='fixture',
        reason='Synthetic acceptance record',evidence=['fixture only'],expires=time.time()+60)
    check_model('gemma3:4b')


def test_new_retrieval_receipt_contains_real_time_and_source_checksum(tmp_path):
    file=tmp_path/'image.jpg';file.write_bytes(b'downloaded bytes')
    receipt=retrieved(file,'https://cdn.example/image.jpg?token=secret')
    assert receipt['source_sha256']==checksum(file)
    assert dt.datetime.fromisoformat(receipt['retrieved_at']).tzinfo is not None
    assert 'secret' not in json.dumps(receipt)
    asset={'provider':'Wikimedia','license':'CC BY 4.0','artist':'Creator','source':'https://example/image'}
    record=attach(asset,file)
    assert record['retrieved_at']==receipt['retrieved_at']
    assert record['commercial_approval_status']=='pending_review'


def test_legacy_cache_does_not_invent_retrieval_date(tmp_path):
    file=tmp_path/'old.jpg';file.write_bytes(b'old asset');os.utime(file,(100,100))
    record=attach({'provider':'Wikimedia','license':'Public domain'},file)
    assert record['retrieved_at'] is None and record['source_sha256'] is None
    assert 'mtime' in record['legacy_evidence_gap']


def test_tampered_cached_source_receipt_is_not_reused(tmp_path):
    file=tmp_path/'asset';file.write_bytes(b'one');retrieved(file,'https://example/asset')
    file.write_bytes(b'two')
    record=attach({'provider':'Wikimedia','license':'CC0'},file)
    assert record['retrieved_at'] is None and record['source_sha256'] is None


def test_scoped_receipt_expiry_revocation_and_hash_chain(fixture):
    root,*_=fixture
    clock=[100.0];reviews=Reviews(root,clock=lambda:clock[0])
    kwargs=dict(actor='operator',reason='Fixture',evidence=['fixture'],expires=200)
    reviews.record('scope','fingerprint','commercial_saas',**kwargs)
    assert reviews.find('scope','fingerprint','commercial_saas')
    assert reviews.find('scope','changed','commercial_saas') is None
    assert reviews.find('scope','fingerprint','commercial_content') is None
    reviews.record('scope','fingerprint','commercial_saas',revoked=True,**kwargs)
    assert reviews.find('scope','fingerprint','commercial_saas') is None
    clock[0]=201
    assert reviews.find('scope','fingerprint','commercial_saas') is None
    rows=json.loads(reviews.path.read_text());rows[0]['reason']='changed';atomic_json(reviews.path,rows)
    with pytest.raises(ValueError):reviews.events()


def test_initial_package_blocks_and_never_claims_legal_clearance(fixture):
    root,script,registry,*_=fixture
    report=build(script,root,'fixture',registry=registry)
    assert report['status']=='BLOCKED' and report['legal_clearance'] is False
    assert all((root/name).exists() for name in ('compliance_report.json','compliance_report.md','content_provenance.json'))
    assert 'Automated evidence checks are not legal clearance' in (root/'compliance_report.md').read_text()


def test_evidenced_fixture_can_reach_human_review_without_legal_clearance(fixture):
    report=clear_fixture(fixture)
    assert report['status']=='READY_FOR_HUMAN_REVIEW',report['unresolved_compliance_concerns']
    assert report['legal_clearance'] is False
    assert report['supporting_artifacts']


def test_asset_review_is_invalidated_when_content_changes(fixture):
    root,script,registry,pick,*_=fixture
    assert clear_fixture(fixture)['publication_allowed']
    Image.new('RGB',(32,32),(88,22,11)).save(pick['local_path'])
    report=build(script,root,'fixture',registry=registry)
    assert report['status']=='BLOCKED'


def test_asset_review_is_bound_to_production_context(fixture):
    root,script,registry,*_=fixture
    clear_fixture(fixture)
    changed=dict(script,title='Changed potentially sensitive context')
    assert build(changed,root,'fixture',registry=registry)['status']=='BLOCKED'


def test_composite_graphic_keeps_imported_backdrop_rights(fixture):
    root,script,registry,pick,*_=fixture
    pick['provenance']['components']=[{'provider_id':'wikimedia','asset_sha256':'a'*64,'license':'CC BY 4.0','creator':'Photographer',
        'source_url':'https://example/painting','retrieved_at':None,'source_sha256':None,'representation':'illustrative'}]
    atomic_json(root/'visuals/picks.json',{'0':pick})
    report=build(script,root,'fixture',registry=registry)
    assert len(report['assets'])==2
    assert report['assets'][1]['provider_id']=='wikimedia'
    assert report['assets'][1]['unresolved_concerns']


def test_synthetic_visual_cannot_be_approved_as_authentic_archive(fixture):
    root,script,registry,pick,*_=fixture
    pick['provenance']['synthetic']=True
    atomic_json(root/'visuals/picks.json',{'0':pick})
    report=build(script,root,'fixture',registry=registry)
    asset=report['assets'][0]
    Reviews(root).record(asset['review_scope'],asset['review_fingerprint'],'commercial_saas',actor='fixture',reason='Fixture',
        evidence=['fixture'],expires=time.time()+3600,representation='archival')
    result=build(script,root,'fixture',registry=registry)
    assert any('Known synthetic' in v for v in result['unresolved_compliance_concerns'])
    assert result['ai_disclosure_recommendations']['realistic_synthetic_review_required']


def test_citation_status_in_script_is_not_invented_independent_verification(fixture):
    root,script,registry,*_=fixture
    script['research']=[{'claim':'Unverified historical assertion','status':'verified','sources':[{'name':'No actual URL'}]}]
    report=build(script,root,'fixture',registry=registry)
    assert report['research_source_report'][0]['independently_verified_by_software'] is False
    assert report['research_source_report'][0]['issues']


def test_render_and_delivery_licensing_are_separate(fixture,tmp_path):
    root,script,registry,*_=fixture
    jobs,artifacts,service,principal,key=service_for(fixture,tmp_path)
    build(script,root,key,registry=registry)
    video=publish_fixture(root,artifacts,key)
    with pytest.raises(ComplianceStop):service.resume(principal,key,True)
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,video['id'])
    assert jobs.get(key)['state']=='awaiting_approval'
    report=next(r for r in service.artifacts_list(principal,key) if r['name']=='production/compliance_report.json')
    assert service.artifact_access(principal,key,report['id'])['access']


def test_reviewed_export_can_complete_and_get_scoped_access(fixture,tmp_path):
    root,*_=fixture
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    clear_fixture(fixture,key);video=publish_fixture(root,artifacts,key)
    assert service.resume(principal,key,True)['state']=='completed'
    assert service.artifact_access(principal,key,video['id'])['access']


def test_export_replacement_invalidates_previous_compliance_package(fixture,tmp_path):
    root,*_=fixture
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    clear_fixture(fixture,key);publish_fixture(root,artifacts,key)
    (root/'production.mp4').write_bytes(b'replacement export')
    video=artifacts.put('tenant',key,'production/production.mp4',root/'production.mp4',kind='deliverable')
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,video['id'])


def test_partial_package_upload_blocks_delivery(fixture,tmp_path):
    root,*_=fixture
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    clear_fixture(fixture,key);video=publish_fixture(root,artifacts,key)
    (root/'compliance_report.md').write_text('changed/incomplete human package')
    artifacts.put('tenant',key,'production/compliance_report.md',root/'compliance_report.md',kind='report')
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,video['id'])


def test_changed_registry_blocks_previously_reviewed_delivery(fixture,tmp_path):
    root,_,registry,*_=fixture
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    clear_fixture(fixture,key);video=publish_fixture(root,artifacts,key)
    data=json.loads(registry.path.read_text());data['providers']['programmatic']['approval_status']='prohibited';atomic_json(registry.path,data)
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,video['id'])


def test_expired_review_package_blocks_delivery(fixture,tmp_path):
    root,*_=fixture
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    report=clear_fixture(fixture,key);report['valid_until']=time.time()-1
    atomic_json(root/'compliance_report.json',report);video=publish_fixture(root,artifacts,key)
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,video['id'])


def test_thumbnail_exports_are_also_gated(fixture,tmp_path):
    root,script,registry,*_=fixture
    (root/'production.mp4').unlink()
    image=root/'thumbnails/primary.jpg';image.parent.mkdir();Image.new('RGB',(64,64)).save(image)
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    build(script,root,key,registry=registry)
    for name in ('compliance_report.json','compliance_report.md','content_provenance.json'):artifacts.put('tenant',key,'production/'+name,root/name,kind='report')
    row=artifacts.put('tenant',key,'production/thumbnails/primary.jpg',image,kind='deliverable')
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,row['id'])


def test_fail_closed_package_replaces_a_stale_passing_report(fixture):
    root,script,registry,*_=fixture
    clear_fixture(fixture)
    (root/'.gilded_echo/compliance_reviews.json').write_text('corrupt')
    report=build_safe(script,root,'fixture',registry=registry)
    assert report['status']=='BLOCKED'
    assert json.loads((root/'compliance_report.json').read_text())['publication_allowed'] is False


def test_publishing_preparation_failure_replaces_stale_clear_package(fixture):
    root,script,registry,*_=fixture
    clear_fixture(fixture)
    report=build_safe(script,root,'fixture',registry=registry,failure_reason='metadata preparation failed')
    assert report['status']=='BLOCKED' and report['publication_allowed'] is False


@pytest.mark.parametrize('license',['All rights reserved','CC BY-NC 4.0','CC BY-ND 4.0','CC BY-SA 4.0'])
def test_unhandled_licence_restrictions_are_not_erased_by_review(fixture,license):
    root,script,registry,pick,*_=fixture
    pick.update(provider='Original',license=license,source='https://example/asset',artist='Creator')
    pick.pop('provenance');attach(pick,Path(pick['local_path']));atomic_json(root/'visuals/picks.json',{'0':pick})
    report=build(script,root,'fixture',registry=registry)
    assert report['assets'][0]['unresolved_concerns']


def test_explicit_import_is_not_falsely_reported_as_historical_download(fixture,tmp_path):
    root,_,_,pick,*_=fixture
    evidence=tmp_path/'permission.txt';evidence.write_text('Synthetic fixture permission; no real legal approval')
    path=Path(pick['local_path']);os.utime(path,(100,100))
    record=register_asset(root,path,provider='user-supplied',source_url=None,creator='Fixture owner',license='customer-owned',license_url=None,evidence_file=evidence)
    assert record['retrieval_method']=='explicit local intake'
    assert record['original_remote_retrieval_date'] is None
    assert abs(dt.datetime.fromisoformat(record['retrieved_at']).timestamp()-time.time())<5
    assert record['commercial_approval_status']=='pending_review'


def test_missing_model_revision_remains_a_gap_despite_scoped_review(fixture):
    root,script,registry,*_=fixture
    rows=[{'kind':'model','name':'unidentified-weights','provider_id':'programmatic','revision':None}]
    atomic_json(root/'.gilded_echo/runtime_licenses.json',rows)
    Reviews(root).record('runtime:model:unidentified-weights',digest(rows[0]),'commercial_saas',actor='fixture',reason='Fixture',evidence=['fixture'],expires=time.time()+3600)
    report=build(script,root,'fixture',registry=registry)
    assert any('revision is unknown' in v for v in report['unresolved_compliance_concerns'])


def test_inventory_captures_actual_licence_files_without_approving_packages(tmp_path):
    from compliance.inventory import collect
    result=collect(tmp_path/'inventory',project_root=tmp_path)
    inventory=json.loads((tmp_path/'inventory/software_inventory.json').read_text())
    sbom=json.loads((tmp_path/'inventory/sbom.cdx.json').read_text())
    assert result['packages']>0 and result['licence_files']>0
    assert inventory['legal_clearance'] is False
    assert all(p['review_status']=='pending_review' for p in inventory['packages'])
    assert sbom['bomFormat']=='CycloneDX' and sbom['specVersion']=='1.6'
    entry=next(r for p in inventory['packages'] for r in p['license_files'])
    assert checksum(tmp_path/'inventory'/entry['file'])==entry['sha256']


def test_response_cache_receipt_binds_exact_response_and_model(tmp_path):
    from compliance.provenance import cache_model_receipt,cached_model_revision
    path=tmp_path/'response.json';path.write_text('{"answer":42}')
    assert cached_model_revision(path,'fixture-model') is None
    cache_model_receipt(path,'fixture-model','original-revision')
    assert cached_model_revision(path,'fixture-model')=='original-revision'
    assert cached_model_revision(path,'different-model') is None
    path.write_text('{"answer":99}')
    assert cached_model_revision(path,'fixture-model') is None


def test_llm_cache_keeps_producer_revision_instead_of_current_model(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from pydantic import BaseModel
    import settings
    from src.llm import LocalLLM
    import compliance.provenance as provenance
    monkeypatch.delenv('GILDED_ECHO_COMPLIANCE_CONTEXT',raising=False)
    monkeypatch.setenv('GILDED_ECHO_CACHE_ROOT',str(tmp_path/'cache'))
    monkeypatch.setenv('GILDED_ECHO_RUN_DIR',str(tmp_path/'run'))
    settings.get.cache_clear()
    revision=['original-revision'];calls=[]
    monkeypatch.setattr(provenance,'model_revision',lambda name,**kw:revision[0])
    class Result(BaseModel):answer:int
    class Client:
        def chat(self,**kw):
            calls.append(kw)
            return SimpleNamespace(message=SimpleNamespace(content='{"answer":42}'))
    try:
        first=LocalLLM('fixture');first.client=Client()
        assert first.generate_structured('system','question',Result).answer==42
        revision[0]='changed-tag-revision'
        second=LocalLLM('fixture');second.client=Client()
        assert second.generate_structured('system','question',Result).answer==42
        runtime=json.loads((tmp_path/'run/.gilded_echo/runtime_licenses.json').read_text())
        assert [r['revision'] for r in runtime]==['original-revision']
        assert len(calls)==1
        for receipt in (tmp_path/'cache').rglob('*.model-receipt'):receipt.unlink()
        second.generate_structured('system','question',Result)
        runtime=json.loads((tmp_path/'run/.gilded_echo/runtime_licenses.json').read_text())
        assert runtime[-1]['revision'] is None and len(calls)==1
    finally:settings.get.cache_clear()


def test_vision_cache_keeps_original_revision_and_flags_legacy_gap(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from src.visual_quality import VisualQualityEvaluator
    import compliance.provenance as provenance
    monkeypatch.delenv('GILDED_ECHO_COMPLIANCE_CONTEXT',raising=False)
    monkeypatch.setenv('GILDED_ECHO_RUN_DIR',str(tmp_path/'run'))
    revision=['original-vision-revision'];calls=[]
    monkeypatch.setattr(provenance,'model_revision',lambda name,**kw:revision[0])
    verdict={'description':'Synthetic fixture','relevance_score':80,'quality_score':80,'contains_people':False,
        'is_texture_or_background':False,'is_book_cover':False,'is_historically_appropriate':True,'reason':'Fixture only'}
    class Client:
        def chat(self,**kw):
            calls.append(kw)
            return SimpleNamespace(message=SimpleNamespace(content=json.dumps(verdict)))
    image=tmp_path/'fixture.png';Image.effect_noise((640,360),80).convert('RGB').save(image)
    def judge():return VisualQualityEvaluator(model='fixture',cache_dir=tmp_path/'cache',client=Client())
    assert judge().evaluate(image,'fixture','fixture').quality_score==80
    revision[0]='changed-vision-revision'
    judge().evaluate(image,'fixture','fixture')
    runtime=json.loads((tmp_path/'run/.gilded_echo/runtime_licenses.json').read_text())
    assert [r['revision'] for r in runtime]==['original-vision-revision'] and len(calls)==1
    path=next((tmp_path/'cache').rglob('*.json'))
    entry=json.loads(path.read_text());entry.pop('model_revision');atomic_json(path,entry)
    judge().evaluate(image,'fixture','fixture')
    runtime=json.loads((tmp_path/'run/.gilded_echo/runtime_licenses.json').read_text())
    assert runtime[-1]['revision'] is None and len(calls)==1


@pytest.mark.parametrize('expiry',[float('inf'),float('nan')])
def test_nonfinite_review_expiry_is_rejected(fixture,tmp_path,expiry):
    root,*_=fixture
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    report=clear_fixture(fixture,key);report['valid_until']=expiry
    # Deliberately malformed external JSON; the normal writer forbids NaN/Infinity.
    (root/'compliance_report.json').write_text(json.dumps(report))
    video=publish_fixture(root,artifacts,key)
    with pytest.raises(ComplianceStop):service.artifact_access(principal,key,video['id'])


def test_remote_ollama_never_inherits_local_weight_identity(tmp_path,monkeypatch):
    from compliance.provenance import model_revision
    monkeypatch.setenv('OLLAMA_MODELS',str(tmp_path))
    path=tmp_path/'manifests/registry.ollama.ai/library/fixture/latest'
    path.parent.mkdir(parents=True);path.write_text('synthetic model manifest')
    assert model_revision('fixture',host='http://127.0.0.1:11434')==checksum(path)
    assert model_revision('fixture',host='https://remote-ollama.example') is None


def test_review_cli_uses_original_runtime_fingerprint(fixture,monkeypatch,capsys):
    import sys
    from compliance.__main__ import main
    root,script,registry,_,runtime=fixture
    atomic_json(root/'script.json',script)
    monkeypatch.setenv('GILDED_ECHO_PROVIDER_REGISTRY',str(registry.path))
    monkeypatch.setattr(sys,'argv',['compliance','review','--root',str(root),'--scope','runtime:render_environment:synthetic-renderer',
        '--actor','synthetic-operator','--reason','Synthetic test only','--evidence','fixture-only'])
    main()
    assert json.loads(capsys.readouterr().out)['legal_clearance'] is False
    assert Reviews(root).find('runtime:render_environment:synthetic-renderer',digest(runtime[0]),'commercial_saas')


def test_worker_checkpoint_preserves_review_evidence_and_unicode_package_hashes(fixture,tmp_path,monkeypatch):
    from production.worker import Worker,WorkerConfig
    old_root,script,registry,pick,runtime=fixture
    root=old_root.rename(tmp_path/'production')
    pick['local_path']=str(root/'visuals/assets/original.png')
    pick['title']='Illustration — café'
    atomic_json(root/'visuals/picks.json',{'0':pick})
    fixture=(root,script,registry,pick,runtime)
    _,artifacts,service,principal,key=service_for(fixture,tmp_path)
    assert clear_fixture(fixture,key)['publication_allowed']
    # Evidence is private and can contain references whose redaction would break its hash chain.
    Reviews(root).record('private-fixture','fixture','commercial_saas',actor='fixture',reason='Synthetic test',
        evidence=['https://private.example/evidence?token=fixture-private-reference'],expires=time.time()+3600)
    private_sha=checksum(root/'.gilded_echo/compliance_reviews.json')
    monkeypatch.setenv('GILDED_ECHO_PROVIDER_REGISTRY',str(registry.path))
    atomic_json(tmp_path/'request.json',script)
    worker=Worker(service.jobs,artifacts,WorkerConfig(tmp_path/'state',tmp_path/'finance.sqlite3'))
    worker._checkpoint(service.jobs.get(key),tmp_path)
    video=next(r for r in artifacts.list('tenant',key) if r['name']=='production/production.mp4')
    assert service.artifact_access(principal,key,video['id'])
    restored=tmp_path/'restored';restored.mkdir()
    worker._hydrate(service.jobs.get(key),restored)
    assert checksum(restored/'production/.gilded_echo/compliance_reviews.json')==private_sha
    assert Reviews(restored/'production').events()
    for name in ('compliance_report.json','compliance_report.md','content_provenance.json'):
        assert 'fixture-private-reference' not in (restored/'production'/name).read_text()


def test_all_compliance_package_formats_redact_sensitive_source_metadata(fixture):
    root,script,registry,pick,*_=fixture
    pick['title']='token=fixture-private-value'
    pick['provenance']['rights_metadata']={'api_key':'fixture-private-value'}
    atomic_json(root/'visuals/picks.json',{'0':pick})
    build(script,root,'fixture',registry=registry)
    for name in ('compliance_report.json','compliance_report.md','content_provenance.json'):
        assert 'fixture-private-value' not in (root/name).read_text()


def test_cached_narration_identity_binds_audio_and_voice(tmp_path,monkeypatch):
    import compliance.provenance as provenance
    wav=tmp_path/'beat.wav';wav.write_bytes(b'synthetic audio fixture')
    meta=tmp_path/'beat.json';atomic_json(meta,{'words':[]})
    assert provenance.cached_voice_revisions(meta,wav,'fixture')==(None,None)
    monkeypatch.setattr(provenance,'model_revision',lambda name:'original-kokoro')
    monkeypatch.setattr(provenance,'voice_revision',lambda name:'original-voice')
    receipt=provenance.voice_cache_receipt(wav,'fixture')
    atomic_json(meta,{'compliance_provenance':receipt})
    monkeypatch.setattr(provenance,'model_revision',lambda name:'changed-kokoro')
    assert provenance.cached_voice_revisions(meta,wav,'fixture')==('original-kokoro','original-voice')
    assert provenance.cached_voice_revisions(meta,wav,'different-voice')==(None,None)
    wav.write_bytes(b'replaced audio')
    assert provenance.cached_voice_revisions(meta,wav,'fixture')==(None,None)


def test_legacy_chart_data_does_not_inherit_rights_from_filename(tmp_path,monkeypatch):
    import compliance.datasets as datasets
    monkeypatch.setattr(datasets,'DATA_ROOT',tmp_path)
    (tmp_path/'unemployment.csv').write_text('date,value\n2008-01-01,5.0\n')
    script={'chapters':[{'beats':[{'visual':{'graphic':{'type':'chart','series':'unemployment','from':'2008-01'}}}]}]}
    row=datasets.records(script,'fixture')[0]
    assert row['license']=='UNKNOWN' and row['provider_id']=='research-data-imports'
    assert row['retrieved_at'] is None and row['asset_sha256']
    assert row['production_usage'][0]['selection']=={'from':'2008-01'}


def test_new_chart_extraction_retains_source_and_derived_hashes(tmp_path,monkeypatch):
    import fetch_series
    import compliance.datasets as datasets
    monkeypatch.setattr(fetch_series,'OUT',tmp_path);monkeypatch.setattr(datasets,'DATA_ROOT',tmp_path)
    response=[{'url':'https://api.bls.gov/publicAPI/v1/timeseries/data/','sha256':'a'*64,
        'retrieved_at':dt.datetime.now(dt.timezone.utc).isoformat()}]
    fetch_series.write_series('unemployment',[('2008-01-01',5.0)],response,2008,2008)
    script={'chapters':[{'beats':[{'visual':{'graphic':{'type':'chart','series':'unemployment'}}}]}]}
    row=datasets.records(script,'fixture')[0]
    assert row['provider_id']=='bls-data' and row['license']=='Public domain'
    assert row['source_sha256']!=row['asset_sha256']
    assert row['rights_metadata']['source_responses']==response
    assert row['commercial_approval_status']=='pending_review'
    (tmp_path/'unemployment.csv').write_text('changed data')
    assert datasets.records(script,'fixture')[0]['provider_id']=='research-data-imports'


def test_short_cta_terms_are_checked_before_loading_voice_model(tmp_path,monkeypatch):
    import studio
    import compliance.registry as registry
    seen=[]
    def guard(name):
        seen.append(name)
        if name=='kokoro-voice-bm_george':raise ComplianceStop('Synthetic unapproved voice test')
    monkeypatch.setattr(registry,'check_model',guard)
    with pytest.raises(ComplianceStop):studio.short_cta_voice({},'Synthetic test',tmp_path,'fixture',{})
    assert seen==['kokoro','kokoro-voice-bm_george']


def test_legacy_short_cta_cache_keeps_missing_revision_explicit(tmp_path,monkeypatch):
    import studio
    import numpy as np
    import soundfile as sf
    monkeypatch.setenv('GILDED_ECHO_RUN_DIR',str(tmp_path))
    sf.write(tmp_path/'fixture_cta.wav',np.zeros(24000,dtype=np.float32),24000)
    atomic_json(tmp_path/'fixture_cta.json',{'key':studio.voice_cache_key('Synthetic test','bm_george',0.95),'words':[]})
    result=studio.short_cta_voice({},'Synthetic test',tmp_path,'fixture',{})
    assert result[2]==1.0
    rows=json.loads((tmp_path/'.gilded_echo/runtime_licenses.json').read_text())
    assert {r['kind'] for r in rows}=={'model','voice'} and all(r['revision'] is None for r in rows)


def test_cover_derivative_keeps_parent_rights_and_requires_its_own_review(fixture):
    from compliance.provenance import derived
    root,script,registry,*_=fixture
    cover=root/'thumbnails/generated.jpg';cover.parent.mkdir();Image.new('RGB',(64,36)).save(cover)
    derived(cover,root/'production.mp4','Synthetic test extraction')
    report=build(script,root,'fixture',registry=registry)
    asset=next(a for a in report['assets'] if a['kind']=='cover')
    assert asset['license']=='derived-production-output'
    assert asset['rights_metadata']['derived_from_tracked_source_sha256']==checksum(root/'production.mp4')
    assert asset['created_at'] and asset['commercial_approval_status']=='pending_review'
    assert any('scoped human review' in v for v in asset['unresolved_concerns'])
    (root/'production.mp4').write_bytes(b'changed parent master')
    asset=next(a for a in build(script,root,'fixture',registry=registry)['assets'] if a['kind']=='cover')
    assert asset['license']=='UNKNOWN'


def test_untracked_legacy_cover_does_not_inherit_blanket_documentary_rights(fixture):
    root,script,registry,*_=fixture
    cover=root/'thumbnails/legacy.jpg';cover.parent.mkdir();Image.new('RGB',(64,36)).save(cover)
    asset=next(a for a in build(script,root,'fixture',registry=registry)['assets'] if a['kind']=='cover')
    assert asset['license']=='UNKNOWN' and asset['provider_id']=='user-supplied'


def test_compliance_commit_can_refresh_workspace_index_without_nested_sqlite_writer(fixture,tmp_path,monkeypatch,capsys):
    import sys
    from compliance.__main__ import main
    from production.worker import Worker,WorkerConfig
    from production.tenancy import TenantAccess
    old,script,registry,pick,runtime=fixture
    root=old.rename(tmp_path/'production');pick['local_path']=str(root/'visuals/assets/original.png')
    atomic_json(root/'visuals/picks.json',{'0':pick})
    fixture=(root,script,registry,pick,runtime)
    jobs,artifacts,service,principal,key=service_for(fixture,tmp_path)
    principal=Principal('tenant','operator',frozenset({'admin','platform:admin'}))
    access=TenantAccess(jobs);workspace=access.provision(principal,'tenant','Synthetic workspace','operator')
    with jobs.transaction() as db:db.execute('UPDATE jobs SET workspace=? WHERE id=?',(workspace,key))
    monkeypatch.setenv('GILDED_ECHO_PROVIDER_REGISTRY',str(registry.path))
    atomic_json(tmp_path/'request.json',script)
    worker=Worker(jobs,artifacts,WorkerConfig(tmp_path/'state',tmp_path/'finance.sqlite3'))
    worker._checkpoint(jobs.get(key),tmp_path)
    checkout=tmp_path/'review-checkout'
    for command in ('checkout-job','commit-job'):
        monkeypatch.setattr(sys,'argv',['compliance',command,'--state',str(tmp_path),'--tenant','tenant','--job',key,'--workspace',str(checkout)])
        main()
    assert 'Evidence committed' in capsys.readouterr().out
    assert jobs.get(key)['state']=='awaiting_approval'


def test_working_short_overlays_remain_private_checkpoints(fixture,tmp_path,monkeypatch):
    from production.worker import Worker,WorkerConfig
    from production.contracts import AuthorizationError
    old,script,registry,pick,runtime=fixture
    root=old.rename(tmp_path/'production');pick['local_path']=str(root/'visuals/assets/original.png')
    atomic_json(root/'visuals/picks.json',{'0':pick})
    overlay=root/'shorts/01_header.png';overlay.parent.mkdir();Image.new('RGBA',(64,64),(0,0,0,0)).save(overlay)
    fixture=(root,script,registry,pick,runtime)
    jobs,artifacts,service,principal,key=service_for(fixture,tmp_path)
    # Existing releases previously exposed these intermediate PNGs as deliverables.
    artifacts.put('tenant',key,'production/shorts/01_header.png',overlay,kind='deliverable')
    monkeypatch.setenv('GILDED_ECHO_PROVIDER_REGISTRY',str(registry.path))
    atomic_json(tmp_path/'request.json',script)
    Worker(jobs,artifacts,WorkerConfig(tmp_path/'state',tmp_path/'finance.sqlite3'))._checkpoint(jobs.get(key),tmp_path)
    row=next(r for r in artifacts.list('tenant',key) if r['name']=='production/shorts/01_header.png')
    assert row['kind']=='checkpoint'
    with pytest.raises(AuthorizationError):service.artifact_access(principal,key,row['id'])

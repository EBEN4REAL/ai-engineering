"""Offline synthetic editorial/platform fixtures; no actual legal approval or platform posts."""
import copy
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
from pathlib import Path
import time

import pytest
from PIL import Image

from compliance.provenance import atomic_json,checksum,digest
from compliance.registry import ComplianceStop
from content import calendar,packages
from content.service import ContentService
from content.platforms import (CredentialLease,EnvironmentCredentials,OAuthState,PublishingService,PublicationReceipt,
    DefinitelyNotSubmitted,PublishingUnavailable,analytics_unavailable)
from production.contracts import Principal,AuthorizationError,Conflict
from production.jobs import JobStore
from production.tenancy import TenantAccess


@pytest.fixture
def setup(tmp_path,monkeypatch):
    jobs=JobStore(tmp_path/'jobs.sqlite3');service=ContentService(jobs)
    owner=Principal('alpha','owner',frozenset({'admin','platform:admin'}))
    workspace=service.access.provision(owner,'alpha','Synthetic tests','owner')
    beta=Principal('beta','other',frozenset({'admin','platform:admin'}))
    other=service.access.provision(beta,'beta','Other synthetic tenant','other')
    root=tmp_path/'production';root.mkdir()
    script={'slug':'fixture','title':'Synthetic original fixture','summary':'An invented infrastructure test.',
        'chapters':[{'title':'Fixture','beats':[{'text':'Synthetic test'}]}],
        'shorts':[{'slug':'short-one','title':'First test','beats':[0,0],'description':'Independent test context.',
            'editorial':{'hook':'First hook','context':'First context','conclusion':'First conclusion'}},
            {'slug':'short-two','title':'Second test','beats':[1,1],'description':'Different test context.',
            'editorial':{'hook':'Second hook','context':'Second context','conclusion':'Second conclusion'}}]}
    atomic_json(root/'script.json',script)
    (root/'fixture.mp4').write_bytes(b'synthetic long video fixture, not an encoded video')
    (root/'captions.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nSynthetic fixture\n\n')
    (root/'captions.vtt').write_text('WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nSynthetic fixture\n')
    (root/'thumbnails').mkdir()
    for name in ('A','B'):Image.new('RGB',(64,36),(10,40,80)).save(root/'thumbnails'/f'{name}.jpg')
    (root/'shorts/thumbnails').mkdir(parents=True)
    for n,s in enumerate(script['shorts'],1):
        stem=f'{n:02d}_{s["slug"]}'
        (root/'shorts'/f'{stem}.mp4').write_bytes(('Synthetic vertical test '+str(n)).encode())
        for ext in ('srt','vtt'):(root/'shorts'/f'{stem}.{ext}').write_text('Synthetic subtitle fixture')
        Image.new('RGB',(36,64),(n,20,30)).save(root/'shorts/thumbnails'/f'{stem}.jpg')
    for report in ('compliance_report.json','content_provenance.json','cost_report.json'):atomic_json(root/report,{'synthetic_fixture':True})
    (root/'compliance_report.md').write_text('Synthetic fixture; no real licence approval')
    def fake_probe(path):
        vertical=path.parent.name=='shorts'
        return {'width':1080 if vertical else 1920,'height':1920 if vertical else 1080,'duration_seconds':60 if vertical else 900,'codec':'h264','audio_codec':'aac'}
    monkeypatch.setattr(packages,'probe',fake_probe)
    indexed=service.ingest_local(owner,workspace,script,root)
    return jobs,service,owner,workspace,root,script,indexed,beta,other


def approve(setup,monkeypatch):
    jobs,service,owner,workspace,root,script,indexed,*_=setup
    monkeypatch.setattr(service,'check_source',lambda principal,item:({'kind':'local','root':str(root)},script))
    for key in indexed['content_ids'].values():
        service.review(owner,key,quality=80,evergreen=True,hook='Distinct independent hook',context='Self-contained narrative context',
            conclusion='A satisfying standalone conclusion',watermark_free=True,reason='Synthetic test only; no actual legal/editorial approval',approved=True)
    return indexed['content_ids']


def channel(setup,platform='youtube',**changes):
    _,service,owner,workspace,*_=setup
    profile=copy.deepcopy(json.loads(Path('config/channel_profiles.v1.json').read_text())['profiles'][0])
    profile.update(platform=platform,account_reference='synthetic-account');profile.update(changes)
    if platform in ('instagram','tiktok'):profile['rules'].pop('long_form',None)
    return service.channel(owner,workspace,profile)


def test_packages_reuse_masters_for_all_six_destination_formats(setup):
    _,_,_,_,root,script,*_=setup
    report=packages.write(script,root)
    assert set(report['items'][0]['platforms'])=={'youtube_long','facebook_video'}
    assert set(report['items'][1]['platforms'])=={'youtube_short','facebook_reel','instagram_reel','tiktok'}
    assert report['published'] is False and report['live_api_configured'] is False
    assert report['items'][1]['parent_key']=='documentary'
    assert len(list(root.rglob('*.mp4')))==3
    before=[r['fingerprint'] for r in report['items']]
    atomic_json(root/'cost_report.json',{'updated_report':True})
    assert [r['fingerprint'] for r in packages.write(script,root)['items']]==before


@pytest.mark.parametrize('slug',['../escape','/tmp/escape','documentary','a/b',''])
def test_short_identifiers_cannot_escape_or_replace_documentary(setup,slug):
    root,script=setup[4:6];script['shorts'][0]['slug']=slug
    with pytest.raises(ValueError):packages.write(script,root,derivatives=True)


def test_karaoke_sidecars_reuse_actual_timing_without_inference(tmp_path):
    file=tmp_path/'short.ass';file.write_text('[Events]\nDialogue: 0,0:00:00.20,0:00:00.80,Cap,,0,0,0,,{\\c&H000000&}A full line\nDialogue: 0,0:00:00.80,0:00:01.50,Cap,,0,0,0,,{\\c&HFFFFFF&}A full line\n')
    value=packages.ass_subtitles(file)
    assert value=='1\n00:00:00,200 --> 00:00:01,500\nA full line\n\n'


def test_missing_derivatives_do_not_trigger_video_generation_during_inventory(setup):
    root,script=setup[4:6]
    (root/'shorts/01_short-one.srt').unlink()
    result=packages.inspect(script,root)
    assert 'Subtitle sidecars missing' in result['items'][1]['concerns']
    assert not (root/'shorts/01_short-one.srt').exists()


def test_inventory_relationships_and_idempotent_reindex(setup):
    _,service,owner,workspace,root,script,indexed,*_=setup
    again=service.ingest_local(owner,workspace,script,root)
    assert again['content_ids']==indexed['content_ids']
    rows=service.inventory(owner,workspace)['items'];parent=indexed['content_ids']['documentary']
    assert all(r['parent']==parent for r in rows if r['kind']=='short')
    assert all('source_private' not in r for r in rows)


def test_tenant_and_workspace_boundaries_apply_to_content_and_channels(setup):
    _,service,owner,workspace,_,_,indexed,beta,other=setup
    with pytest.raises(AuthorizationError):service.inventory(beta,workspace)
    with pytest.raises(KeyError):service.review(beta,indexed['content_ids']['documentary'],quality=10,evergreen=False,reason='Fixture')
    ch=channel(setup)
    with pytest.raises(KeyError):service.plan(beta,ch['id'],'2030-01-07')
    viewer=Principal('alpha','viewer',frozenset({'production:read','production:approve'}))
    service.access.membership(owner,workspace,'viewer','viewer')
    with pytest.raises(AuthorizationError):service.review(viewer,indexed['content_ids']['documentary'],quality=50,evergreen=False,reason='Fixture')


def test_unresolved_real_policy_cannot_be_overridden_by_editorial_approval(setup):
    _,service,owner,_,_,_,indexed,*_=setup
    with pytest.raises(ComplianceStop):service.review(owner,indexed['content_ids']['documentary'],quality=90,evergreen=True,watermark_free=True,reason='This cannot waive rights',approved=True)


def test_short_approval_requires_independent_hook_context_and_conclusion(setup,monkeypatch):
    _,service,owner,_,root,script,indexed,*_=setup
    monkeypatch.setattr(service,'check_source',lambda *a:({'kind':'local','root':str(root)},script))
    with pytest.raises(ValueError):service.review(owner,indexed['content_ids']['short-one'],quality=80,evergreen=False,watermark_free=True,reason='Fixture',approved=True)
    with pytest.raises(ValueError):service.review(owner,indexed['content_ids']['documentary'],quality=80,evergreen=False,reason='Fixture',approved=True)


def test_changed_master_invalidates_editorial_review_and_reserved_slots(setup,monkeypatch):
    _,service,owner,workspace,root,script,indexed,*_=setup
    approve(setup,monkeypatch);ch=channel(setup)
    plan=service.plan(owner,ch['id'],'2030-01-07',commit=True)
    assert plan['rows']
    (root/'fixture.mp4').write_bytes(b'changed original master')
    service.ingest_local(owner,workspace,script,root)
    row=next(r for r in service.inventory(owner,workspace)['items'] if r['id']==indexed['content_ids']['documentary'])
    assert row['status']=='draft'
    with service.jobs.connection() as db:
        assert db.execute('SELECT status FROM content_slots WHERE content=?',(row['id'],)).fetchone()[0]=='cancelled'


def test_removed_short_is_archived_instead_of_losing_history(setup):
    _,service,owner,workspace,root,script,indexed,*_=setup
    script['shorts'].pop();service.ingest_local(owner,workspace,script,root)
    assert any(r['id']==indexed['content_ids']['short-two'] and r['status']=='archived' for r in service.inventory(owner,workspace)['items'])


def test_schedule_uses_wat_and_respects_configurable_days_and_times(setup,monkeypatch):
    _,service,owner,*_=setup;approve(setup,monkeypatch);ch=channel(setup)
    result=service.plan(owner,ch['id'],'2030-01-07')
    long=next(r for r in result['rows'] if r['kind']=='long_form')
    assert long['local'].endswith('21:00:00+01:00') and long['utc'].endswith('20:00:00+00:00')
    assert result['timezone']=='Africa/Lagos'
    assert service.plan(owner,ch['id'],'2030-01-07',commit=True)['rows']
    assert len(service.plan(owner,ch['id'],'2030-01-07',commit=True)['rows'])==len(result['rows'])


def seed_allowance(setup,count=25):
    jobs,service,owner,workspace,root,script,indexed,*_=setup
    catalog=packages.inspect(script,root)
    long=copy.deepcopy(catalog['items'][0]);short=copy.deepcopy(catalog['items'][1])
    items=[]
    for n in range(5):
        item=copy.deepcopy(long);item.update(key='doc'+str(n),title='Documentary '+str(n));item['master']['sha256']=digest(['long',n]);item['fingerprint']=digest(item);items.append(item)
        for k in range(count//5):
            item=copy.deepcopy(short);item.update(key=f'short{n}_{k}',parent_key='doc'+str(n),title=f'Short {n} {k}');item['master']['sha256']=digest(['short',n,k]);item['fingerprint']=digest(item);items.append(item)
    catalog['items']=items
    result=service._ingest(owner,workspace,'synthetic-weekly-inventory',{'kind':'local','root':str(root)},script,catalog)
    with jobs.transaction() as db:
        db.execute("UPDATE content_items SET status='archived' WHERE production!=?",(result['production_id'],))
        db.execute("UPDATE content_items SET status='approved',quality=80 WHERE production=?",(result['production_id'],))
    return result


def test_25_shorts_keep_11_in_backlog_instead_of_overbooking_youtube(setup):
    jobs,service,owner,*_=setup;seed_allowance(setup);ch=channel(setup,max_siblings_per_day=2)
    result=service.plan(owner,ch['id'],'2030-01-07',commit=True)
    assert len([r for r in result['rows'] if r['kind']=='long_form'])==5
    assert len([r for r in result['rows'] if r['kind']=='short'])==14
    assert len(result['remaining_backlog'])==11
    assert all(sum(r['local'][:10]==day and r['kind']=='short' for r in result['rows'])<=2 for day in {r['local'][:10] for r in result['rows']})


def test_concurrent_planning_cannot_double_book_or_overschedule(setup):
    _,service,owner,*_=setup;seed_allowance(setup);ch=channel(setup,max_siblings_per_day=2)
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(lambda _:service.plan(owner,ch['id'],'2030-01-07',commit=True),range(2)))
    assert len(results[0]['rows'])==len(results[1]['rows'])==19
    with service.jobs.connection() as db:assert db.execute("SELECT count(*) FROM content_slots WHERE status='scheduled'").fetchone()[0]==19


def test_draft_calendar_is_preview_only_and_month_has_real_bounds(setup):
    _,service,owner,*_=setup;ch=channel(setup)
    result=service.plan(owner,ch['id'],'2030-02-14','month',include_drafts=True)
    assert result['start']=='2030-02-01' and result['end_exclusive']=='2030-03-01'
    assert all(r['status']=='proposal' for r in result['rows'])
    with pytest.raises(ValueError):service.plan(owner,ch['id'],'2030-02-14',commit=True,include_drafts=True)
    with service.jobs.connection() as db:assert db.execute('SELECT count(*) FROM content_slots').fetchone()[0]==0


def test_dst_gaps_are_skipped_and_ambiguous_times_are_not_duplicated():
    profile={'name':'DST test','platform':'youtube','timezone':'America/New_York','rules':{'short':{'days':[6],'times':['01:30','02:30'],'daily_max':2,'weekly_max':14}}}
    rows,gaps=calendar.slots(profile,dt.date(2030,3,10),dt.date(2030,3,11))
    assert len(rows)==1 and len(gaps)==1
    rows,gaps=calendar.slots(profile,dt.date(2030,11,3),dt.date(2030,11,4))
    assert len(rows)==2 and len({r['utc'] for r in rows})==2


def test_bad_profile_frequencies_and_secrets_are_rejected(setup):
    with pytest.raises(ValueError):channel(setup,rules={'short':{'days':[0],'times':['12:00'],'daily_max':0,'weekly_max':10}})
    with pytest.raises(ValueError):channel(setup,account_reference='token=private')


def test_exact_duplicate_masters_are_detected_and_not_repeated_in_calendar(setup,monkeypatch):
    _,service,owner,workspace,root,script,*_=setup
    (root/'shorts/02_short-two.mp4').write_bytes((root/'shorts/01_short-one.mp4').read_bytes())
    service.ingest_local(owner,workspace,script,root);approve(setup,monkeypatch);ch=channel(setup)
    assert service.inventory(owner,workspace)['exact_duplicates']
    assert len([r for r in service.plan(owner,ch['id'],'2030-01-07')['rows'] if r['kind']=='short'])==1


def test_evergreen_priority_uses_recorded_quality_and_age(setup):
    jobs,service,owner,*_=setup;seed_allowance(setup);ch=channel(setup,rules={'long_form':{'days':[0,2,4,5,6],'times':['21:00'],'daily_max':1,'weekly_max':5}})
    with jobs.transaction() as db:
        row=db.execute("SELECT id FROM content_items WHERE status='approved' AND kind='long_form' ORDER BY id LIMIT 1").fetchone()
        db.execute('UPDATE content_items SET evergreen=1,quality=79,created=? WHERE id=?',(time.time()-40*86400,row['id']))
    result=service.plan(owner,ch['id'],'2030-01-07')
    assert next(r for r in result['rows'] if r['kind']=='long_form')['content']==row['id']


def test_export_copies_one_master_for_multiple_platforms_and_preserves_checksum(setup,monkeypatch,tmp_path):
    _,service,owner,_,root,_,indexed,*_=setup;approve(setup,monkeypatch)
    result=service.export(owner,indexed['content_ids']['short-one'],tmp_path/'bundle')
    assert result['video_copies']==1 and result['new_video_encodes']==result['ai_calls']==0
    assert len(list((tmp_path/'bundle').rglob('*.mp4')))==1
    assert len(list((tmp_path/'bundle/platforms').glob('*/metadata.json')))==4
    assert checksum(tmp_path/'bundle/shorts/01_short-one.mp4')==checksum(root/'shorts/01_short-one.mp4')
    with pytest.raises(FileExistsError):service.export(owner,indexed['content_ids']['short-one'],tmp_path/'bundle')


class FakePublisher:
    external=False
    required_scopes=frozenset({'fixture.publish'})
    def __init__(self):self.calls=[];self.mode='ok';self.confirmed=False
    def eligible(self,profile):return True
    def submit(self,item,profile,credentials,idempotency_key):
        self.calls.append(idempotency_key)
        if self.mode=='timeout':raise TimeoutError('sensitive provider details must not be logged')
        if self.mode=='safe':raise DefinitelyNotSubmitted('Fixture: definitely not submitted')
        if self.mode=='slow':time.sleep(0.1)
        return PublicationReceipt('fixture-remote-id')
    def verify(self,remote_id,profile,credentials):return PublicationReceipt(remote_id,'published','https://www.youtube.com/watch/fixture',self.confirmed)


def publisher(setup,monkeypatch):
    _,service,owner,workspace,_,_,indexed,*_=setup;approve(setup,monkeypatch);ch=channel(setup)
    monkeypatch.setenv('GILDED_SYNTHETIC_TEST_TOKEN','synthetic-only-not-real-token')
    bindings={(owner.tenant_id,workspace,ch['id']):{'access_token_env':'GILDED_SYNTHETIC_TEST_TOKEN','expires_at':time.time()+3600,
        'scopes':['fixture.publish'],'account_reference':'synthetic-account','authorized_at':time.time()}}
    credentials=EnvironmentCredentials(service,bindings);fake=FakePublisher();pub=PublishingService(service,credentials,{'youtube':fake})
    row=pub.approve(owner,indexed['content_ids']['documentary'],ch['id'],'Synthetic test approval only')
    return pub,fake,row,ch,credentials,bindings


def test_upload_is_not_publication_until_verified_and_idempotency_is_durable(setup,monkeypatch):
    pub,fake,row,ch,_,_=publisher(setup,monkeypatch);owner=setup[2]
    assert pub.approve(owner,setup[6]['content_ids']['documentary'],ch['id'],'Retry same approval')['id']==row['id']
    assert pub.dispatch(owner,row['id'])['state']=='processing'
    assert pub.verify(owner,row['id'])['state']=='processing'
    fake.confirmed=True
    assert pub.verify(owner,row['id'])['published_verified'] is True
    assert pub.dispatch(owner,row['id'])['state']=='published' and len(fake.calls)==1


def test_default_publishing_has_no_live_or_unofficial_fallback(setup,monkeypatch):
    pub,_,row,*_=publisher(setup,monkeypatch)
    with pytest.raises(PublishingUnavailable):PublishingService(setup[1]).dispatch(setup[2],row['id'])
    pub.publishers['youtube'].external=True
    with pytest.raises(PublishingUnavailable):pub.dispatch(setup[2],row['id'])


def test_timeout_preserves_uncertainty_and_never_blindly_duplicates_upload(setup,monkeypatch):
    pub,fake,row,*_=publisher(setup,monkeypatch);fake.mode='timeout';owner=setup[2]
    assert pub.dispatch(owner,row['id'])['state']=='uncertain'
    with pytest.raises(Conflict):pub.dispatch(owner,row['id'])
    assert len(fake.calls)==1
    assert pub.reconcile(owner,row['id'],evidence='Synthetic provider lookup',remote_id='fixture-remote-id')['state']=='processing'
    fake.confirmed=True
    assert pub.verify(owner,row['id'])['published_verified']


def test_definitely_unsubmitted_retries_are_bounded_and_delayed(setup,monkeypatch):
    pub,fake,row,*_=publisher(setup,monkeypatch);fake.mode='safe';owner=setup[2]
    assert pub.dispatch(owner,row['id'])['state']=='retry'
    with pytest.raises(Conflict):pub.dispatch(owner,row['id'])
    for attempt in (2,3):
        with setup[0].transaction() as db:db.execute('UPDATE content_publications SET next_attempt=0 WHERE id=?',(row['id'],))
        result=pub.dispatch(owner,row['id'])
    assert result['state']=='failed' and len(fake.calls)==3
    with pytest.raises(Conflict):pub.dispatch(owner,row['id'])


def test_concurrent_dispatch_claims_only_one_submission(setup,monkeypatch):
    pub,fake,row,*_=publisher(setup,monkeypatch);fake.mode='slow'
    def dispatch(_):
        try:return pub.dispatch(setup[2],row['id'])['state']
        except Conflict:return 'conflict'
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(dispatch,range(2)))
    assert sorted(results)==['conflict','processing'] and len(fake.calls)==1


def test_credential_revocation_survives_adapter_recreation_and_hides_token(setup,monkeypatch):
    pub,fake,row,ch,credentials,bindings=publisher(setup,monkeypatch);owner=setup[2]
    lease=credentials.resolve(owner,ch['id'],fake.required_scopes)
    assert 'synthetic-only-not-real-token' not in repr(lease)
    credentials.revoke(owner,ch['id'])
    with pytest.raises(AuthorizationError):EnvironmentCredentials(setup[1],bindings).resolve(owner,ch['id'],fake.required_scopes)
    assert pub.status(owner,row['id'])['state']=='needs_review'


def test_oauth_state_is_pkce_bound_one_time_and_tenant_specific(setup):
    _,service,owner,_,_,_,_,beta,*_=setup;ch=channel(setup);flow=OAuthState(service)
    value=flow.begin(owner,ch['id'])
    assert value['code_challenge_method']=='S256' and value['expires_in']==600
    with pytest.raises(KeyError):flow.consume(beta,ch['id'],value['state'])
    assert len(flow.consume(owner,ch['id'],value['state']))>=43
    with pytest.raises(AuthorizationError):flow.consume(owner,ch['id'],value['state'])


def test_manual_upload_history_remains_reported_and_unverified(setup,monkeypatch):
    pub,_,row,*_=publisher(setup,monkeypatch)
    result=pub.record_manual(setup[2],row['id'],remote_id='manual-fixture',url='https://www.youtube.com/watch/fixture',evidence='Synthetic manual report only')
    assert result['state']=='reported_published' and result['published_verified'] is False


def test_analytics_never_returns_fabricated_measurements():
    for platform in ('youtube','facebook','instagram','tiktok'):
        result=analytics_unavailable(platform)
        assert result['available'] is False and result['metrics'] is None and result['observed_at'] is None


def test_ics_handles_unicode_and_does_not_allow_event_injection():
    title='Historical café — '*20+'\r\nBEGIN:VEVENT'
    result=calendar.ical([{'id':'fixture','utc':'2030-01-07T20:00:00+00:00','title':title,'status':'proposal'}])
    assert all(len(line.encode())<=75 for line in result.split('\r\n'))
    assert result.count('\r\nBEGIN:VEVENT')==1
    assert 'Historical café' in result


def test_long_form_promotion_can_share_a_day_with_one_sibling_short(setup,monkeypatch):
    approve(setup,monkeypatch);ch=channel(setup)
    result=setup[1].plan(setup[2],ch['id'],'2030-01-07')
    monday=[r for r in result['rows'] if r['local'].startswith('2030-01-07')]
    assert {r['kind'] for r in monday}=={'long_form','short'}


def test_dispatch_honors_calendar_time_and_cancellation_requires_new_approval(setup,monkeypatch):
    pub,fake,row,ch,*_=publisher(setup,monkeypatch);owner=setup[2]
    plan=setup[1].plan(owner,ch['id'],'2030-01-07',commit=True)
    with pytest.raises(Conflict):pub.dispatch(owner,row['id'])
    pub.approve(owner,setup[6]['content_ids']['documentary'],ch['id'],'Synthetic approval of future slot')
    with pytest.raises(Conflict):pub.dispatch(owner,row['id'])
    assert fake.calls==[]
    slot=next(r for r in plan['rows'] if r['content']==setup[6]['content_ids']['documentary'])
    setup[1].cancel_slot(owner,slot['id'],'Synthetic cancellation')
    assert pub.status(owner,row['id'])['state']=='needs_review'

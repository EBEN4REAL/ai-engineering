"""Synthetic terms assessments cannot authorize customer/output rights or changed artifacts."""
import copy
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from compliance.artifacts import issues as artifact_issues
from compliance.registry import Registry
from compliance.reviews import Reviews,provider_review
from compliance.reports import load_policy
from costs import runtime as financial
import settings
from compliance.provenance import digest


@pytest.fixture
def authority(tmp_path,monkeypatch):
    shared=tmp_path/'trusted-provider-terms';shared.mkdir()
    production=tmp_path/'production';production.mkdir()
    monkeypatch.setenv('GILDED_ECHO_PROVIDER_REVIEW_ROOT',str(shared))
    data=copy.deepcopy(Registry().data)
    data['providers']['fixture']={**copy.deepcopy(data['providers']['gemma3-4b']),
        'name':'Synthetic provider, no real commercial approval','execution_artifacts':[]}
    path=tmp_path/'registry.json';path.write_text(json.dumps(data))
    return shared,production,Registry(path)


def record(root,registry,*,scope='provider:fixture',context='commercial_content',review_kind='engineering_terms',revoked=False):
    return Reviews(root).record(scope,registry.fingerprint('fixture'),context,actor='synthetic-test-only',
        reason='Synthetic test; no actual rights grant',evidence=['fixture-only'],expires=time.time()+60,
        review_kind=review_kind,revoked=revoked)


def test_trusted_terms_can_be_reused_only_for_local_content(authority):
    shared,production,registry=authority;record(shared,registry)
    receipt=provider_review(production,'fixture',registry,'commercial_content')
    assert receipt and receipt['review_kind']=='engineering_terms'
    assert provider_review(production,'fixture',registry,'commercial_saas') is None


@pytest.mark.parametrize('scope,context',[('research','commercial_content'),('asset:voice:x','commercial_content'),
    ('runtime:voice:x','commercial_content'),('provider:fixture','commercial_saas')])
def test_technical_review_cannot_assert_human_asset_or_saas_approval(authority,scope,context):
    shared,_,registry=authority
    with pytest.raises(ValueError,match='engineering terms'):
        record(shared,registry,scope=scope,context=context)


def test_local_revocation_takes_precedence_over_shared_terms(authority):
    shared,production,registry=authority
    record(shared,registry);record(production,registry,review_kind='operator',revoked=True)
    assert provider_review(production,'fixture',registry,'commercial_content') is None


def test_changed_provider_terms_invalidate_the_reused_assessment(authority):
    shared,production,registry=authority;record(shared,registry)
    registry.data['providers']['fixture']['license']='Changed synthetic terms'
    assert provider_review(production,'fixture',registry,'commercial_content') is None


def test_tampered_terms_evidence_is_not_reused(authority):
    shared,production,registry=authority
    evidence=shared/'assessment.json';assessment={'synthetic':True}
    evidence.write_text(json.dumps(assessment))
    Reviews(shared).record('provider:fixture',registry.fingerprint('fixture'),'commercial_content',
        actor='synthetic-test',reason='Synthetic evidence binding, not a rights grant',
        evidence=[str(evidence),'assessment-sha256:'+digest(assessment)],expires=time.time()+60,review_kind='engineering_terms')
    assert provider_review(production,'fixture',registry,'commercial_content')
    evidence.write_text('{"synthetic":false}')
    with pytest.raises(ValueError,match='evidence changed'):
        provider_review(production,'fixture',registry,'commercial_content')


def test_untyped_operator_record_in_shared_store_does_not_grant_content_access(authority):
    shared,production,registry=authority;record(shared,registry,review_kind='operator')
    assert provider_review(production,'fixture',registry,'commercial_content') is None


def test_reviewed_voice_still_cannot_be_approved_for_saas_by_a_receipt():
    registry=Registry()
    assert registry.issues('kokoro-voice-bm_george','commercial_saas',reviewed=True)
    assert registry.get('kokoro-voice-bm_george')['approval_status']=='restricted'


def test_exact_cached_artifact_hash_is_required_and_no_download_is_attempted(tmp_path,monkeypatch):
    import huggingface_hub
    file=tmp_path/'cached.pt';file.write_bytes(b'abc')
    monkeypatch.setattr(huggingface_hub,'try_to_load_from_cache',lambda *a:str(file))
    row={'execution_artifacts':[{'kind':'huggingface','repo_id':'synthetic/test','filename':'voice.pt',
        'bytes':3,'sha256':hashlib.sha256(b'abc').hexdigest()}]}
    assert artifact_issues(row)==[]
    file.write_bytes(b'abd')
    assert 'checksum differs' in artifact_issues(row)[0]
    monkeypatch.setattr(huggingface_hub,'try_to_load_from_cache',lambda *a:None)
    assert 'not cached' in artifact_issues(row)[0]


def test_changed_model_manifest_is_rejected_without_inference(monkeypatch):
    import requests
    monkeypatch.setattr(settings,'get',lambda:SimpleNamespace(ollama_host='http://127.0.0.1:11434'))
    monkeypatch.setattr(requests,'get',lambda *a,**kw:SimpleNamespace(raise_for_status=lambda:None,
        json=lambda:{'models':[{'name':'fixture','digest':'changed'}]}))
    row={'execution_artifacts':[{'kind':'ollama','model':'fixture','manifest_digest':'reviewed'}]}
    assert 'manifest differs' in artifact_issues(row)[0]


def test_local_terms_assessment_never_authorizes_a_remote_inference_provider(monkeypatch):
    import requests
    monkeypatch.setattr(settings,'get',lambda:SimpleNamespace(ollama_host='https://remote.example'))
    monkeypatch.setattr(requests,'get',lambda *a,**kw:pytest.fail('No remote API call is allowed'))
    assert 'local inference only' in artifact_issues({'execution_artifacts':[{'kind':'ollama','model':'fixture','manifest_digest':'x'}]})[0]


def test_content_context_does_not_disable_publication_safeguards(monkeypatch):
    monkeypatch.delenv('GILDED_ECHO_PUBLICATION_POLICY',raising=False)
    monkeypatch.setenv('GILDED_ECHO_COMPLIANCE_CONTEXT','commercial_content')
    policy=load_policy()
    assert policy['context']=='commercial_content'
    for field in ('require_asset_review','require_research_review','require_runtime_rights_review','require_disclosure_review'):
        assert policy[field] is True
    assert policy['allow_raw_media_distribution'] is False


def test_explicit_saas_publication_policy_is_not_downgraded_by_local_context(monkeypatch):
    monkeypatch.setenv('GILDED_ECHO_COMPLIANCE_CONTEXT','commercial_content')
    assert load_policy(Path('config/publication_policy.v1.json'))['context']=='commercial_saas'


@pytest.mark.parametrize('header,minimum',[('120',120),('0',1),('invalid',1),('NaN',1),('-5',1)])
def test_provider_retry_after_is_respected(header,minimum):
    assert financial.retry_delay(header,0)==minimum


def test_http_date_retry_after_is_respected(monkeypatch):
    monkeypatch.setattr(financial.time,'time',lambda:0)
    assert financial.retry_delay('Thu, 01 Jan 1970 00:02:00 GMT',0)==120


def test_retry_wait_remains_cancellable(monkeypatch):
    checks=[];slept=[]
    def check():
        checks.append(True)
        if len(checks)==2:raise RuntimeError('Synthetic cancellation')
    monkeypatch.setattr(financial,'check',check)
    monkeypatch.setattr(financial.time,'sleep',slept.append)
    with pytest.raises(RuntimeError,match='Synthetic cancellation'):financial._wait_retry(120)
    assert slept==[1]

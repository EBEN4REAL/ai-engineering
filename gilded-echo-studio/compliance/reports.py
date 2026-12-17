"""Deterministic customer compliance packages and fail-closed publication gates."""
import datetime as dt
import html
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

from compliance.provenance import attach,atomic_json,checksum,digest,public_url,review_fingerprint
from compliance.registry import Registry,ROOT,ComplianceStop,provider_id
from compliance.reviews import Reviews

REPRESENTATIONS={'archival','illustrative','reenactment','synthetic','programmatic','not_applicable','unknown'}
NOTICE='Automated evidence checks are not legal clearance. Copyright, factual accuracy, consent, contracts and jurisdiction require appropriate human/legal review.'


def delivery_file(root,path):
    relative=path.relative_to(root)
    publishing=path.name=='publishing_manifest.json' or (relative.parts[0]=='publishing' and path.suffix.lower() in ('.json','.md'))
    has_media=any(root.glob('*.mp4')) or any((root/'shorts').glob('*.mp4')) if publishing else False
    suffix=path.suffix.lower()
    video_or_captions=suffix in ('.mp4','.srt','.vtt') and (path.parent==root or relative.parts[0]=='shorts')
    cover=suffix in ('.jpg','.jpeg','.png') and (relative.parts[0]=='thumbnails' or len(relative.parts)>2 and relative.parts[:2]==('shorts','thumbnails'))
    return path.name in ('youtube_upload.md','description.txt','shorts_upload.md') or (publishing and has_media) or video_or_captions or cover


def load_policy(path=None):
    data=json.loads(Path(path or os.environ.get('GILDED_ECHO_PUBLICATION_POLICY') or ROOT/'config/publication_policy.v1.json').read_text())
    context=os.environ.get('GILDED_ECHO_COMPLIANCE_CONTEXT')
    if path is None and not os.environ.get('GILDED_ECHO_PUBLICATION_POLICY') and context in ('commercial_content','commercial_saas'):
        data['context']=context
    if data.get('schema_version')!=1 or data.get('context') not in ('commercial_content','commercial_saas'):
        raise ValueError('versioned commercial publication policy required')
    for name in ('require_asset_review','require_research_review','require_runtime_rights_review','require_disclosure_review','block_unknown_representation','allow_raw_media_distribution'):
        if type(data.get(name)) is not bool:raise ValueError('explicit boolean publication policy required')
    if type(data.get('max_provider_review_age_days')) is not int or not 1<=data['max_provider_review_age_days']<=366:
        raise ValueError('bounded provider verification age required')
    return data


def _json(path,default):
    try:return json.loads(Path(path).read_text())
    except FileNotFoundError:return default


def asset_records(script,root,production_id,shots=None):
    root=Path(root)
    picks=_json(root/'visuals/picks.json',{})
    picks.update(_json(root/'additional_assets.json',{}))
    registered=_json(root/'.gilded_echo/asset_rights.json',{})
    usage={str(s['index']):{'shot':s['index']+1,'start':s['start'],'end':s['end'],'beats':s.get('beats',[])} for s in shots or []}
    records=[]
    for key,pick in picks.items():
        local=Path(pick.get('local_path') or '')
        if not local.is_absolute():local=root/local
        record=dict(pick.get('provenance') or {})
        if local.is_file():
            copy=dict(pick,provenance=record)
            record=attach(copy,local)
        else:
            record.setdefault('asset_sha256',None)
            record['evidence_gap']='Asset file missing; provenance cannot be checksum-verified.'
        record.update(asset_id=pick.get('id',key),title=pick.get('title',''),kind=pick.get('kind','unknown'))
        record.update(registered.get(record.get('asset_sha256'),{}))
        record.setdefault('provider_id',provider_id(pick.get('provider','unknown')))
        record.setdefault('source_url',public_url(pick.get('source')))
        record.setdefault('license',pick.get('license','UNKNOWN'))
        record.setdefault('creator',pick.get('artist'))
        record.setdefault('license_url',public_url(pick.get('license_url')))
        shot=usage.get(key) or record.get('production_usage') or {'shot':int(key)+1 if key.isdigit() else key}
        uses=[{'production_id':production_id,'output':'documentary',**shot}]
        for short in script.get('shorts',[]):
            span=short.get('beats',[])
            if len(span)==2 and any(span[0]<=b<=span[1] for b in shot.get('beats',[])):
                uses.append({'production_id':production_id,'output':'short:'+str(short.get('slug','unknown')),'derived_from_shot':shot.get('shot')})
        record['production_usage']=uses
        records.append(record)
        for n,component in enumerate(record.get('components',[])):
            component=dict(component,asset_id=str(record['asset_id'])+':component:'+str(n),kind='component',production_usage=uses)
            component.update(registered.get(component.get('asset_sha256'),{}))
            records.append(component)
    from compliance.datasets import records as datasets
    records.extend(datasets(script,production_id))
    # Independent covers are not silently licensed by the documentary's inputs.
    # A matching creation receipt may link them to an already tracked input/master.
    known={r['asset_sha256'] for r in records if r.get('asset_sha256')}
    masters={checksum(p) for p in [*root.glob('*.mp4'),*(root/'shorts').glob('*.mp4')] if p.is_file() and not p.is_symlink()}
    for path in sorted(root.rglob('*')):
        if path.suffix.lower() not in ('.jpg','.jpeg','.png') or not path.is_file() or path.is_symlink() or not delivery_file(root,path):continue
        sha=checksum(path)
        if sha in known:continue
        from compliance.provenance import sidecar
        receipt=_json(sidecar(path),{})
        valid=receipt.get('asset_sha256')==sha and receipt.get('source_sha256') in known|masters and receipt.get('created_at')
        record={'asset_id':'cover:'+path.relative_to(root).as_posix(),'title':path.name,'kind':'cover','asset_sha256':sha,
            'provider_id':'programmatic' if valid else 'user-supplied','license':'derived-production-output' if valid else 'UNKNOWN',
            'creator':'Production-derived cover; underlying creators retain rights' if valid else None,
            'source_sha256':receipt.get('source_sha256') if valid else None,'created_at':receipt.get('created_at') if valid else None,
            'representation':'illustrative' if valid else 'unknown','synthetic':False,
            'rights_metadata':{'derived_from_tracked_source_sha256':receipt['source_sha256']} if valid else {},
            'modifications':[receipt['creation_method']] if valid else [],
            'production_usage':[{'production_id':production_id,'output':'cover','path':path.relative_to(root).as_posix()}],
            'commercial_approval_status':'pending_review'}
        record.update(registered.get(sha,{}));records.append(record)
    return records


def _licence_issues(record):
    licence=(record.get('license') or '').strip().lower()
    issues=[]
    if re.search(r'\b(nc|nd|noncommercial|non-commercial|no derivatives)\b',licence):
        issues.append('Noncommercial/no-derivatives terms are incompatible with the configured adapted-commercial pipeline policy')
    elif 'by-sa' in licence or 'by sa' in licence:
        issues.append('ShareAlike adaptation delivery is not implemented by the default policy; review downstream licensing or use another asset')
    elif licence not in ('original','derived-production-output','custom_permission','customer-owned','cc0','cc0 1.0','public domain','pdm','public domain mark','public domain mark 1.0','pixabay content license','by') and not re.fullmatch(r'cc[ -]by(?:[ -]sa)?(?: \d(?:\.\d)?)?(?: [a-z-]{2,6})?',licence):
        issues.append('Unknown asset licence; an approval checkbox cannot replace a licence grant')
    if licence=='derived-production-output' and (not record.get('created_at') or record.get('rights_metadata',{}).get('derived_from_tracked_source_sha256')!=record.get('source_sha256')):
        issues.append('Local derivative source/creation evidence missing; no independent rights grant is inferred')
    if licence not in ('original','derived-production-output'):
        private_permission=licence in ('custom_permission','customer-owned') and record.get('rights_metadata',{}).get('permission_evidence_sha256')
        if licence in ('custom_permission','customer-owned') and not private_permission:issues.append('Written permission/ownership evidence checksum missing')
        if not record.get('source_url') and not private_permission:issues.append('Original source/landing URL missing')
        if not record.get('retrieved_at'):issues.append('Actual retrieval date missing; legacy file timestamps are not evidence')
        if not record.get('source_sha256'):issues.append('Downloaded source checksum missing')
        if not record.get('license_url') and not private_permission:issues.append('Licence/legal-code URL missing')
    if licence=='by' or 'cc by' in licence or 'cc-by' in licence:
        if not record.get('creator') or str(record['creator']).lower()=='unknown':issues.append('Required creator attribution missing')
    if not record.get('asset_sha256'):issues.append('Asset checksum missing')
    if record.get('evidence_gap'):issues.append(record['evidence_gap'])
    return issues


def build(script,root,production_id=None,*,registry=None,policy=None,shots=None,binding_script_sha256=None):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    registry=registry or Registry();policy=policy or load_policy()
    context=policy['context'];reviews=Reviews(root)
    production_id=production_id or os.environ.get('GILDED_ECHO_PRODUCTION_ID') or script.get('slug') or 'local-production'
    deliveries=sorted(p for p in root.rglob('*') if p.is_file() and not p.is_symlink() and delivery_file(root,p))
    has_output=bool(deliveries)
    assets=asset_records(script,root,production_id,shots)
    binding_script_sha256=binding_script_sha256 or digest(script)
    for asset in assets:asset['production_context_sha256']=binding_script_sha256
    unresolved=[];providers={}
    valid_until=[time.time()+policy['max_provider_review_age_days']*86400]
    def receipt_deadline(receipt):
        if receipt:valid_until.append(receipt['expires'])
    def provider(key):
        if key in providers:return
        row=registry.get(key)
        from compliance.reviews import provider_review
        review=provider_review(root,key,registry,context)
        receipt_deadline(review)
        problems=registry.issues(key,context,bool(review))
        verified=row.get('verification_date')
        if verified:valid_until.append(dt.datetime.combine(dt.date.fromisoformat(verified),dt.time(),dt.timezone.utc).timestamp()+policy['max_provider_review_age_days']*86400)
        if verified and (dt.datetime.now(dt.timezone.utc).date()-dt.date.fromisoformat(verified)).days>policy['max_provider_review_age_days']:
            problems.append(key+': provider terms verification is stale')
        providers[key]={'name':row['name'],'license':row['license'],'approval_status':row['approval_status'],
            'permissions':row['permissions'],'verification_date':verified,'source_url':row['source_url'],'terms_url':row['terms_url'],
            'attribution_requirements':row['attribution_requirements'],'usage_restrictions':row['usage_restrictions'],
            'legal_uncertainties':row['legal_uncertainties'],'review_receipt':review['hash'] if review else None}
        unresolved.extend(problems)
    original_set=digest(sorted(review_fingerprint(a) for a in assets if a.get('license')=='original'))
    original_review=reviews.find('originals',original_set,context)
    for asset in assets:
        provider(asset['provider_id'])
        asset['review_fingerprint']=review_fingerprint(asset)
        asset['review_scope']='asset:'+str(asset['asset_id'])+':'+str(asset.get('asset_sha256'))
        receipt=reviews.find(asset['review_scope'],asset['review_fingerprint'],context)
        if not receipt and asset.get('license')=='original':receipt=original_review
        receipt_deadline(receipt)
        representation=(receipt or {}).get('representation') or asset.get('representation','unknown')
        if representation not in REPRESENTATIONS:representation='unknown'
        asset['representation']=representation
        issues=_licence_issues(asset)
        if policy['require_asset_review'] and not receipt:issues.append('Asset copyright/noncopyright/client-use rights need scoped human review')
        if policy['block_unknown_representation'] and representation=='unknown':issues.append('Archival/illustrative/reenactment/synthetic classification needs review')
        if asset.get('synthetic') and representation!='synthetic':issues.append('Known synthetic material cannot be classified as archival or an authentic event recording')
        asset['display_label_recommendation']={'synthetic':'AI-generated reconstruction — illustrative',
            'reenactment':'Historical reenactment','illustrative':'Illustrative material; not a recording of the described event',
            'archival':'Archival source claimed; verify date/event in the research review','programmatic':'Original explanatory graphic'}.get(representation,'Classification pending')
        asset['commercial_approval_status']='restricted' if not issues else 'pending_review'
        asset['review_receipt']=receipt['hash'] if receipt else None
        asset['unresolved_concerns']=issues
        asset['attribution_text']=' | '.join(str(v) for v in (asset.get('title'),asset.get('creator'),asset.get('credit'),asset.get('source_url'),asset.get('license'),asset.get('license_url')) if v)
        unresolved.extend(str(asset['asset_id'])+': '+v for v in issues)
    runtime=_json(root/'.gilded_echo/runtime_licenses.json',[])
    music=[];voice=[]
    for index,item in enumerate(runtime):
        key=item.get('provider_id') or provider_id(item['name'])
        provider(key)
        scope='runtime:'+item['kind']+':'+item['name']
        receipt=reviews.find(scope,digest(item),context)
        receipt_deadline(receipt)
        item=dict(item,review_scope=scope,review_fingerprint=digest(item),review_receipt=receipt['hash'] if receipt else None)
        runtime[index]=item
        if policy['require_runtime_rights_review'] and not receipt:
            unresolved.append(scope+': exact model/voice/font/software terms and artefact identity need review')
        if policy['require_runtime_rights_review'] and item['kind'] in ('model','voice') and not item.get('revision'):
            unresolved.append(scope+': actual model/voice revision is unknown; a review checkbox cannot establish missing identity')
        if item['kind']=='voice':voice.append(item)
        if item['kind']=='music':music.append(item)
    if (root/'narration.wav').exists() and not voice:
        sha=checksum(root/'narration.wav')
        record=_json(root/'.gilded_echo/asset_rights.json',{}).get(sha)
        if record:
            provider(record['provider_id']);scope='asset:voice:'+sha
            fingerprint=review_fingerprint(dict(record,production_context_sha256=binding_script_sha256))
            receipt=reviews.find(scope,fingerprint,context);receipt_deadline(receipt)
            issues=_licence_issues(record)
            if not receipt:issues.append('Recording/voice consent and downstream rights need scoped review')
            voice.append(dict(record,name='narration.wav',review_scope=scope,review_fingerprint=fingerprint,
                              review_receipt=receipt['hash'] if receipt else None,unresolved_concerns=issues))
            unresolved.extend('Narration: '+v for v in issues)
        else:
            voice.append({'name':'existing narration','provider_id':'user-supplied','sha256':sha,'status':'origin/voice licence unknown'})
            unresolved.append('Narration exists without a voice/model or authorized recording provenance receipt')
    from production.music import enabled as generated_music
    if script.get('music') and not generated_music(script):
        registered=_json(root/'.gilded_echo/asset_rights.json',{})
        for track in script['music']:
            path=Path(track)
            if not path.is_absolute():path=ROOT/path
            sha=checksum(path) if path.is_file() else None
            record=registered.get(sha)
            if record:
                provider(record['provider_id']);scope='asset:music:'+sha
                fingerprint=review_fingerprint(dict(record,production_context_sha256=binding_script_sha256))
                receipt=reviews.find(scope,fingerprint,context);receipt_deadline(receipt)
                issues=_licence_issues(record)
                if not receipt:issues.append('Track rights and permitted customer/destination use need scoped human review')
                music.append(dict(record,name=path.name,review_scope=scope,review_fingerprint=fingerprint,
                                  review_receipt=receipt['hash'] if receipt else None,unresolved_concerns=issues))
                unresolved.extend('Music '+path.name+': '+v for v in issues)
            else:
                provider('music-imports')
                music.append({'name':path.name,'sha256':sha,'status':'imported track; source/recording/client licence must be reviewed'})
                unresolved.append('Imported music requires track-specific source, rights-holder and customer/destination licence receipts')
    if generated_music(script) and (script.get('score') or (root/'score.wav').exists()) and not any(r.get('provider_id')=='score-programmatic' for r in music):
        music.append({'name':'score.py','provider_id':'score-programmatic','status':'configured; actual generation not yet recorded'})
        if has_output:unresolved.append('Configured procedural score has no execution/rights record')
    claims=script.get('research',[])
    research_receipt=reviews.find('research',digest(claims),context)
    receipt_deadline(research_receipt)
    research=[]
    for i,claim in enumerate(claims,1):
        sources=[{'name':s.get('name'),'url':public_url(s.get('url')),'published':s.get('published')} for s in claim.get('sources',[]) if isinstance(s,dict)]
        problems=[]
        if not sources or any(not s['url'] for s in sources):problems.append('Missing valid source URL; citation existence/content has not been verified')
        if claim.get('status') not in ('verified','qualified','disputed'):problems.append('Claim is unverified or has an invalid status')
        if claim.get('status') in ('qualified','disputed') and not claim.get('note'):problems.append('Uncertainty must be explained and reflected in narration')
        research.append({'claim':claim.get('claim'),'sources':sources,'author_claimed_status':claim.get('status'),
                         'independently_verified_by_software':False,'human_review_receipt':research_receipt['hash'] if research_receipt else None,'issues':problems})
        unresolved.extend(f'Research claim {i}: '+v for v in problems)
    if claims and policy['require_research_review'] and not research_receipt:unresolved.append('Research sources/factual claims need an independent scoped human review; script statuses are not verification')
    if has_output and not claims and not research_receipt:
        unresolved.append('No research source/claim manifest; supply claims/sources or an evidence-backed editorial review confirming no material factual claims')
    if has_output and not assets:unresolved.append('No visual asset provenance recorded for generated video')
    if has_output and not any(r['kind']=='render_environment' for r in runtime):unresolved.append('Actual font/FFmpeg/render environment licence record missing')
    disclosure={'destination':'youtube','policy_url':'https://support.google.com/youtube/answer/14328491',
        'realistic_synthetic_review_required':any(a.get('synthetic') or a.get('representation')=='synthetic' for a in assets),
        'recommendations':['Never describe synthetic reconstructions as genuine archival photography.',
            'Review current upload AI/altered-content setting for realistic synthetic scenes, real-person imitation and applicable music.',
            'Description text alone is not evidence that the destination upload disclosure was selected.',
            'Review voice likeness/consent and label reenactments and illustrative footage in context.'],
        'description_supplied_by_author':script.get('disclosure'),
        'actual_destination_upload_setting_verified':False}
    disclosure['review_scope']='disclosure';disclosure['review_fingerprint']=digest(disclosure)
    disclosure_receipt=reviews.find('disclosure',disclosure['review_fingerprint'],context)
    receipt_deadline(disclosure_receipt)
    disclosure['review_receipt']=disclosure_receipt['hash'] if disclosure_receipt else None
    if has_output and policy['require_disclosure_review'] and not disclosure_receipt:unresolved.append('Disclosure/representation plan needs human review before customer delivery/publication')
    outputs=[]
    for path in deliveries:
        if path.is_file() and not path.is_symlink():outputs.append({'name':path.relative_to(root).as_posix(),'sha256':checksum(path),'bytes':path.stat().st_size})
    report={'schema_version':1,'production_id':production_id,'created_at':dt.datetime.now(dt.timezone.utc).isoformat(),
        'legal_clearance':False,'notice':NOTICE,'status':'BLOCKED' if unresolved else 'READY_FOR_HUMAN_REVIEW',
        'publication_allowed':not unresolved,'context':context,'registry_version':registry.data['version'],'registry_sha256':registry.digest,
        'policy':policy,'policy_sha256':digest(policy),'script_sha256':digest(script),'job_script_sha256':binding_script_sha256,
        'valid_until':min(valid_until),'outputs':outputs,
        'assets':assets,'asset_attribution_report':assets,'research_source_report':research,
        'research_review_scope':'research','research_review_fingerprint':digest(claims),
        'originals_review_scope':'originals','originals_review_fingerprint':original_set,
        'music_licensing':music,'voice_licensing':voice,'runtime_dependencies':runtime,'providers':providers,
        'ai_disclosure_recommendations':disclosure,'unresolved_compliance_concerns':sorted(set(unresolved)),
        'commercial_usage_restrictions':['Customer receives only rights actually granted; no exclusive ownership or general sublicence to third-party media is implied.',
            'Raw stock assets, weights, fonts and source media are not part of the customer licence grant.',
            'Provider, asset, source, voice and jurisdiction-specific restrictions continue to apply even after an operator review.']}
    # No absolute worker paths, credentials, or private review contract bodies are published.
    from production.security import redact
    from production.portability import transform
    report=redact(transform(report,root))
    lines=['# Production compliance package','',f'Production: {production_id}',f"Status: **{report['status']}**",'',NOTICE,'',
        '## Unresolved concerns','',*[f'- {html.escape(v)}' for v in report['unresolved_compliance_concerns']],
        '', '## Asset attribution and representation','']
    for asset in report['assets']:
        lines.extend([f"- {html.escape(str(asset['asset_id']))}: {html.escape(asset.get('attribution_text',''))}",
            f"  Representation: {asset.get('representation')}; label: {asset.get('display_label_recommendation')}; checksum: {asset.get('asset_sha256')}"])
    for title,key in [('Research sources','research_source_report'),('Music licensing','music_licensing'),('Voice licensing','voice_licensing'),('AI disclosure plan','ai_disclosure_recommendations'),('Commercial usage restrictions','commercial_usage_restrictions')]:
        lines.extend(['',f'## {title}','', '```json',json.dumps(report[key],indent=2,ensure_ascii=False),'```'])
    (root/'compliance_report.md').write_text('\n'.join(lines)+'\n')
    atomic_json(root/'content_provenance.json',{'schema_version':1,'production_id':production_id,'assets':report['assets']})
    report['supporting_artifacts']=[{'name':name,'sha256':checksum(root/name)} for name in ('compliance_report.md','content_provenance.json')]
    atomic_json(root/'compliance_report.json',report)
    return report


class PublicationGate:
    def __init__(self,artifacts,registry=None,policy=None):
        self.artifacts=artifacts;self.registry=registry or Registry();self.policy=policy

    def __call__(self,job):
        registry=Registry(self.registry.path);policy=self.policy or load_policy()
        rows=self.artifacts.list(job['tenant'],job['id'])
        deliverables=[r for r in rows if r['kind']=='deliverable']
        if not deliverables:return  # bookkeeping-only job; no media is delivered
        reports=[r for r in rows if r['name']=='production/compliance_report.json' and r['kind']=='report']
        if not reports:raise ComplianceStop('Compliance package missing; preserve work and run the compliance stage')
        with tempfile.TemporaryDirectory(prefix='gilded-compliance-') as temp:
            path=Path(temp)/'report.json'
            self.artifacts.materialize(reports[-1]['id'],job['tenant'],job['id'],path)
            report=json.loads(path.read_text())
        if report.get('production_id')!=job['id'] or report.get('registry_sha256')!=registry.digest or report.get('policy_sha256')!=digest(policy) or report.get('job_script_sha256')!=digest(job['config']['script']):
            raise ComplianceStop('Compliance package identity/policy/registry changed; regenerate it')
        if not isinstance(report.get('valid_until'),(float,int)) or not math.isfinite(report['valid_until']) or report['valid_until']<=time.time():
            raise ComplianceStop('Compliance review or terms verification expired; refresh the package')
        # The worker's script slug/input paths are normalized internally; media and
        # catalog hashes bind this report to the current immutable job artifacts.
        recorded={'production/'+r['name']:r['sha256'] for r in report.get('outputs',[])}
        if any(recorded.get(r['name'])!=r['sha256'] for r in deliverables):
            raise ComplianceStop('Export changed after compliance review; regenerate the compliance package')
        supporting={r['name']:r['sha256'] for r in report.get('supporting_artifacts',[])}
        catalog={r['name']:r['sha256'] for r in rows}
        if set(supporting)!= {'compliance_report.md','content_provenance.json'} or any(catalog.get('production/'+name)!=sha for name,sha in supporting.items()):
            raise ComplianceStop('Compliance package upload is incomplete or inconsistent')
        if report.get('status')!='READY_FOR_HUMAN_REVIEW' or report.get('publication_allowed') is not True:
            raise ComplianceStop('Commercial rights or disclosure review is unresolved; see compliance_report.json')
        return report


def build_safe(script,root,production_id=None,*,failure_reason=None,**kwargs):
    """Never leave an older passing package in place after evidence processing fails."""
    try:
        if failure_reason:raise ValueError('production package preparation failed')
        return build(script,root,production_id,**kwargs)
    except Exception as exc:
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        report={'schema_version':1,'production_id':production_id or script.get('slug','local-production'),
            'status':'BLOCKED','publication_allowed':False,'legal_clearance':False,'notice':NOTICE,
            'unresolved_compliance_concerns':[f'Compliance evidence processing failed ({type(exc).__name__}); operator review required'],
            'outputs':[],'assets':[]}
        atomic_json(root/'compliance_report.json',report)
        atomic_json(root/'content_provenance.json',{'production_id':report['production_id'],'assets':[],'status':'INCOMPLETE'})
        (root/'compliance_report.md').write_text('# Compliance package: BLOCKED\n\n'+NOTICE+'\n\n'+report['unresolved_compliance_concerns'][0]+'\n')
        return report

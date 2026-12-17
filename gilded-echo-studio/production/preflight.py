"""Bounded, non-inference checks before starting production; no model downloads."""
from dataclasses import asdict
import datetime as dt
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

from compliance.provenance import atomic_json,digest,model_revision
from compliance.registry import Registry as Providers,ROOT
from compliance.reviews import Reviews
from costs.pricing import Registry as Prices,decimal,money,dollars
from errors import ProductionError
import settings

EXPENSIVE={'voice','score','visuals','review','render','kit','shorts','package','qa','thumbnail'}
STAGES=EXPENSIVE|{'cost','usage','compliance','prune'}


class PreflightFailure(ProductionError):pass


def effective_memory():
    import monitor
    total=settings.total_memory_gb();available=monitor.available_memory_gb()
    # Linux /proc can report the VM/host rather than a worker's memory allowance.
    for maximum,current in [(Path('/sys/fs/cgroup/memory.max'),Path('/sys/fs/cgroup/memory.current')),
                            (Path('/sys/fs/cgroup/memory/memory.limit_in_bytes'),Path('/sys/fs/cgroup/memory/memory.usage_in_bytes'))]:
        try:
            limit=int(maximum.read_text());used=int(current.read_text())
            if 0<limit<2**60:
                total=min(total,limit/2**30) if total else limit/2**30
                free=max(0,limit-used)/2**30
                available=min(available,free) if available is not None else free
                break
        except (OSError,ValueError):pass
    return {'total_gib':total,'available_gib':available,'cpu_cores':os.cpu_count()}


def local_model_files(voice):
    try:
        from huggingface_hub import try_to_load_from_cache
        required=['config.json','kokoro-v1_0.pth','voices/'+voice+'.pt']
        found={name:isinstance(try_to_load_from_cache('hexgrad/Kokoro-82M',name),str) for name in required}
        found['english_tokenizer']=importlib.util.find_spec('en_core_web_sm') is not None
        return found
    except (ImportError,OSError,ValueError):return {}


def _policy(path=None):
    data=json.loads(Path(path or os.environ.get('GILDED_ECHO_PREFLIGHT_POLICY') or ROOT/'config/preflight.v1.json').read_text())
    if data.get('schema_version')!=1:raise ValueError('versioned preflight policy required')
    for name in ('minimum_disk_gib','disk_headroom_gib','disk_gib_per_output_minute','minimum_available_memory_gib',
                 'render_memory_gib_per_job','voice_memory_gib','vision_memory_gib','expected_words_per_second','target_shorts'):
        if type(data.get(name)) not in (int,float) or not math.isfinite(data[name]) or data[name]<=0:raise ValueError('positive finite preflight resource policy required')
    return data


def _configuration(script):
    from content.packages import validate_keys
    from production.security import reject_secrets
    reject_secrets(script);validate_keys(script)
    if not isinstance(script.get('title'),str) or not script['title'].strip():raise ValueError('documentary title required')
    chapters=script.get('chapters')
    if not isinstance(chapters,list) or not 1<=len(chapters)<=100:raise ValueError('one to 100 chapters required')
    beats=[]
    for chapter in chapters:
        if not isinstance(chapter,dict) or not isinstance(chapter.get('beats'),list):raise ValueError('chapter narration beats required')
        beats.extend(chapter['beats'])
    if not 1<=len(beats)<=2000 or any(not isinstance(b,dict) or not isinstance(b.get('text'),str) or not b['text'].strip() for b in beats):raise ValueError('nonempty narration beats required')
    if any(len(b['text'])>10000 for b in beats):raise ValueError('narration beat exceeds supported bound')
    from production.music import validate as validate_music
    validate_music(script)
    for beat in beats:
        visual=beat.get('visual',{})
        if not isinstance(visual,dict) or ('graphic' in visual and not isinstance(visual['graphic'],dict)):
            raise ValueError('visual specifications must be objects')
    speed=script.get('speed',0.95)
    if type(speed) not in (float,int) or not math.isfinite(speed) or not 0.5<=speed<=2:raise ValueError('narration speed must be between 0.5 and 2')
    target=script.get('target_duration_seconds')
    if target is not None and (type(target) not in (int,float) or not math.isfinite(target) or not 10<=target<=3600):
        raise ValueError('target_duration_seconds must be finite and between 10 and 3600')
    import re
    for name in ('voice','lang'):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',script.get(name,'bm_george' if name=='voice' else 'b')):raise ValueError('invalid voice/language identifier')
    for short in script.get('shorts',[]):
        if 'editorial' in short and not isinstance(short['editorial'],dict):raise ValueError('Short editorial assessment must be an object')
        span=short.get('beats')
        if not isinstance(span,list) or len(span)!=2 or any(type(n) is not int for n in span) or not 0<=span[0]<=span[1]<len(beats):raise ValueError('Short beat range is invalid')
    research=script.get('research',[])
    if not isinstance(research,list) or any(not isinstance(c,dict) or not isinstance(c.get('claim'),str)
        or not isinstance(c.get('sources',[]),list) or any(not isinstance(s,dict) for s in c.get('sources',[])) for c in research):
        raise ValueError('research must contain claim objects with source objects')
    return beats


def voice_generation_needed(script,root,stages):
    """Use the engine's cache validator; do not require unused model weights."""
    import studio
    voice=script.get('voice','bm_george');speed=script.get('speed',0.95);lang=script.get('lang','b')
    entries=[]
    if 'voice' in stages:
        entries.extend((b['text'],root/'beats'/f'beat_{n:04d}') for n,b in enumerate(studio.beats_of(script)))
    if 'shorts' in stages:
        entries.extend((s.get('cta',studio.SHORT_CTAS[(n-1)%len(studio.SHORT_CTAS)]),root/'shorts'/f'{n:02d}_{s["slug"]}_cta') for n,s in enumerate(script.get('shorts',[]),1))
    return any(studio.cached_voice(Path(str(stem)+'.wav'),Path(str(stem)+'.json'),
        studio.voice_cache_key(studio.apply_lexicon(text,script.get('lexicon',{})),voice,speed,lang)) is None for text,stem in entries)


def _financial_checks(add,root,budget,tenant,production_id,policy_path,pricing_path,required_metrics=None):
    from costs.ledger import Ledger
    policy=json.loads(Path(policy_path or os.environ.get('GILDED_ECHO_FINANCIAL_POLICY') or ROOT/'config/financial_policy.v1.json').read_text())
    if policy.get('schema_version')!=1:raise ValueError('financial policy schema must be 1')
    for key in ('production_budget_usd','daily_budget_usd','monthly_budget_usd'):money(policy[key])
    for key in ('max_execution_seconds','max_stage_seconds','max_concurrent_jobs','global_max_concurrent_jobs'):
        if type(policy.get(key)) is not int or policy[key]<1:raise ValueError('bounded financial execution policy required')
    for scope in ('operation_limits','daily_limits','monthly_limits'):
        for value in policy[scope].values():decimal(value)
    cap=decimal(budget if budget is not None else policy['production_budget_usd'])
    required_metrics=set(required_metrics or {'wall_seconds'})
    for metric in required_metrics:
        if metric in policy['operation_limits'] and decimal(policy['operation_limits'][metric])<=0:
            add('budget.stage_quota_'+metric,'FAIL','This planned stage requires a disabled usage allowance.')
    add('budget.configuration','PASS' if 0<cap<=decimal(policy['production_budget_usd']) else 'FAIL',
        'Requested budget must be positive and within the configured production cap.',{'requested_usd':str(cap),'policy_cap_usd':policy['production_budget_usd']})
    prices=Prices(pricing_path or os.environ.get('GILDED_ECHO_PRICING_REGISTRY'))
    cloud=os.environ.get('GILDED_ECHO_EXECUTION_KIND','local')=='cloud'
    quote=prices.cloud_quote(policy['max_execution_seconds'])
    add('pricing.cloud','FAIL' if cloud and quote is None else 'WARN' if quote is None else 'PASS',
        'Cloud price projection is unavailable without a verified dated worker quote.' if quote is None else 'Configured worker quote is an estimate, not an invoice charge.',
        {'estimate_for_policy_max_duration_usd':dollars(quote) if quote is not None else None,'pricing_version':prices.data['version'],'pricing_sha256':prices.digest})
    if cloud and quote is not None:add('budget.cloud_bound','PASS' if quote<=money(cap) else 'FAIL','Maximum-duration cloud exposure must fit the production budget.')
    path=Path(os.environ.get('GILDED_ECHO_FINANCE_DB') or ROOT/'output/finance/ledger.sqlite3')
    if not path.exists():
        add('budget.production_starts','FAIL' if decimal(policy['operation_limits'].get('production_starts',0))<=0 else 'PASS','New production starts must have a nonzero allowance.')
        add('budget.admission','PASS','No existing financial state. Atomic admission will recheck limits immediately before each operation.')
        return policy,str(cap)
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=5) as db:
        db.row_factory=sqlite3.Row
        controls={r['key']:json.loads(r['value']) for r in db.execute('SELECT * FROM controls')}
        prod=db.execute('SELECT * FROM productions WHERE id=?',(production_id,)).fetchone() if production_id else db.execute('SELECT * FROM productions WHERE root=? AND tenant=?',(str(Path(root).resolve()),tenant)).fetchone()
        if prod and prod['tenant']!=tenant:raise PermissionError('financial production belongs to a different tenant')
        add('budget.administrative_controls','FAIL' if controls.get('suspend_new_jobs') or prod and (controls.get('kill:'+prod['id']) or prod['state']=='blocked') else 'PASS','Administrative suspension, kill and production-block controls checked.')
        rows=db.execute('SELECT r.* FROM reservations r JOIN productions p ON p.id=r.production WHERE p.tenant=?',(tenant,)).fetchall()
        started=bool(prod and any(r['production']==prod['id'] and r['kind']=='stage' for r in rows))
        add('budget.production_starts','FAIL' if not started and decimal(policy['operation_limits'].get('production_starts',0))<=0 else 'PASS','New production starts must have a nonzero allowance.')
        now=dt.datetime.now(dt.timezone.utc).isoformat()
        for scope,selected,limit in [('daily',[r for r in rows if r['created'][:10]==now[:10] or r['status'] in ('pending','uncertain')],money(policy['daily_budget_usd'])),
                                     ('monthly',[r for r in rows if r['created'][:7]==now[:7] or r['status'] in ('pending','uncertain')],money(policy['monthly_budget_usd'])),
                                     ('production',[r for r in rows if prod and r['production']==prod['id']],min(money(cap),prod['budget']) if prod else money(cap))]:
            exposure=sum(Ledger._exposure(None,r) for r in selected)
            limits=policy['operation_limits' if scope=='production' else scope+'_limits'];exhausted=[]
            for metric,value in limits.items():
                used=sum((decimal(json.loads(r['units'] if r['status'] in ('pending','uncertain') else r['used_units'] or '{}').get(metric,0)) for r in selected),decimal(0))
                needed=metric in required_metrics or metric=='production_starts' and not started
                if needed and used>=decimal(value):exhausted.append(metric)
            add('budget.'+scope,'FAIL' if exposure>=limit or exhausted else 'PASS','Exposure includes concurrent pending and uncertain reservations; admission remains transactional.',{'exposure_usd':dollars(exposure),'limit_usd':dollars(limit),'exhausted_metrics':exhausted})
        uncertain=[r for r in rows if prod and r['production']==prod['id'] and r['status'] in ('pending','uncertain')]
        add('budget.reconciliation','FAIL' if uncertain else 'PASS','Unresolved in-flight/uncertain operations require reconciliation before resume.',{'outstanding_operations':len(uncertain)})
        if prod and budget is not None:add('budget.existing_cap','PASS' if prod['budget']==money(cap) else 'FAIL','An existing production cap cannot be silently changed by a resume command; use an audited financial action.')
    return policy,str(cap)


def evaluate(script=None,root=None,stages=None,*,config=None,budget_usd=None,tenant='local',production_id=None,
             context=None,contact=None,benchmark=False,policy_path=None,pricing_path=None):
    context=context or os.environ.get('GILDED_ECHO_COMPLIANCE_CONTEXT') or 'commercial_content'
    contact=contact or settings.secret('GILDED_ECHO_WIKIMEDIA_CONTACT') or settings.secret('GILDED_ECHO_CONTACT')
    config=config or settings.get();root=Path(root or config.output_root/'unassigned-preflight')
    stages=list(stages or ['voice','visuals','review','render','kit','shorts','package','qa'])
    checks=[]
    def add(key,status,detail,measurements=None):checks.append({'id':key,'status':status,'detail':detail,'measurements':measurements or {}})
    def guard(key,operation):
        try:return operation()
        except Exception as exc:
            detail=f'Check failed ({type(exc).__name__}); configuration/evidence needs operator review.'
            if key=='output.capacity':detail=f'Output capacity/write check failed ({type(exc).__name__}); configure a writable --root or GILDED_ECHO_OUTPUT_ROOT. Existing files are preserved.'
            add(key,'FAIL',detail);return None
    add('compliance.context','PASS' if context in ('commercial_content','commercial_saas') else 'FAIL',
        'Production requires an explicit commercial-content or commercial-SaaS scope; no personal-use bypass is available.',{'context':context})
    policy=guard('preflight.policy',_policy)
    if not policy:return _finish(checks,script,root,stages,config,None,None,benchmark,context)
    add('python','PASS' if sys.version_info>=(3,10) else 'FAIL','Python 3.10 or newer required.',{'version':sys.version.split()[0]})
    add('stages','PASS' if stages and not set(stages)-STAGES else 'FAIL','Requested stages must have implemented interfaces.',{'requested':stages})
    beats=guard('configuration',lambda:_configuration(script)) if script is not None else None
    if beats is not None:add('configuration','PASS','Script shape, identifiers, narration and Short ranges validated.',{'beats':len(beats),'script_sha256':digest(script)})
    else:
        if script is None:add('documentary.selection','WARN','No user-authorized documentary configuration provided. Environment checks cannot authorize production.')
        else:
            # Preserve financial-stop evidence even when the script is invalid;
            # this read-only check performs no model/tool work or admission.
            finance=guard('budget.validation',lambda:_financial_checks(add,root,budget_usd,tenant,production_id,policy_path,pricing_path))
            return _finish(checks,script,root,stages,config,None,finance,benchmark,context)
    if script is not None and set(stages)&{'score','render','shorts'}:
        from production.music import plan as music_plan
        music=music_plan(script)
        add('music.plan','PASS','Editable procedural soundtrack plan; suitability still requires listening.' if music else 'Generated music disabled or imported tracks selected.',music)
    visual=bool('visuals' in stages and beats)
    if visual:
        missing=[n+1 for n,b in enumerate(beats) if not isinstance(b.get('visual'),dict) or not any(b['visual'].get(k) for k in ('graphic','query','commons','pixabay'))]
        add('configuration.visual_plan','FAIL' if missing else 'PASS','Each narration beat needs an explicit visual plan before acquisition.',{'missing_beats':missing})
    commons=visual and any((b.get('visual') or {}).get('commons') or (b.get('visual') or {}).get('query') or ((b.get('visual') or {}).get('graphic') or {}).get('backdrop') for b in beats)
    pixabay=visual and any((b.get('visual') or {}).get('pixabay') for b in beats)
    vision=visual and any((b.get('visual') or {}).get('query') for b in beats)
    voice=bool({'voice','shorts'}&set(stages))
    required={'pydantic'}
    if set(stages)&{'render','review','qa','visuals','voice','shorts','score'}:required|={'numpy','PIL','soundfile'}
    if visual:required|={'requests'}
    if voice:required|={'kokoro','torch','misaki','huggingface_hub'}
    if vision:required|={'ollama'}
    if voice and script is not None and beats is not None:
        need=guard('cache.voice',lambda:voice_generation_needed(script,root,stages))
        if need is False:
            voice=False;required-={'kokoro','torch','misaki','huggingface_hub'}
            add('cache.voice','PASS','Existing validated narration/CTA caches avoid new model loading; their rights/identity remain subject to compliance review.')
    for module in sorted(required):
        found=guard('dependency.'+module,lambda m=module:importlib.util.find_spec(m) is not None)
        if found is not None:add('dependency.'+module,'PASS' if found else 'FAIL','Required module is installed.' if found else 'Required module is missing.')
    needs_media=bool(set(stages)&{'render','shorts','qa','package'})
    if needs_media:
        import doctor,encoding
        found=guard('ffmpeg.capabilities',lambda:doctor.check_ffmpeg(config))
        if found:
            for row in found:add('ffmpeg.'+row.name,{'ok':'PASS','warn':'WARN','fail':'FAIL'}[row.status],row.detail)
            if not any(c.status=='fail' for c in found):
                plan=guard('encoder.probe',lambda:encoding.plan(config,settings.resources(config)))
                if plan:add('encoder.probe','WARN' if config.encoder=='hardware' and not plan.final.hardware else 'PASS','Actual bounded encoder probe completed; hardware is not assumed faster or higher quality.',{'final_encoder':plan.final.name,'hardware':plan.final.hardware,'plan':plan.describe()})
        font=guard('fonts',lambda:doctor.check_fonts(config))
        if font:add('fonts',{'ok':'PASS','warn':'WARN','fail':'FAIL'}[font.status],font.detail)
    duration=None
    if beats:
        duration=sum(len(b['text'].split()) for b in beats)/policy['expected_words_per_second']
        try:
            recorded=float(json.loads((root/'timeline.json').read_text())['total'])
            if not math.isfinite(recorded) or recorded<=0:raise ValueError('invalid timeline duration')
            duration=recorded
        except FileNotFoundError:pass
        except (ValueError,KeyError,TypeError):add('checkpoint.timeline','FAIL','Existing timeline checkpoint is corrupt; preserve it for diagnosis before recovery.')
    resources=settings.resources(config);memory=guard('memory.measurement',effective_memory) or {}
    needed=max(policy['minimum_available_memory_gib'],policy['render_memory_gib_per_job']*resources.render_jobs if set(stages)&{'render','shorts','qa'} else 1,
               policy['voice_memory_gib'] if voice else 1,policy['vision_memory_gib'] if vision else 1)
    available=memory.get('available_gib')
    add('memory.capacity','WARN' if available is None else 'PASS' if available>=needed else 'FAIL','Available memory checked against conservative stage requirements; models are not loaded.',dict(memory,estimated_required_gib=needed))
    disk_needed=max(policy['minimum_disk_gib'],policy['disk_headroom_gib']+(duration or 0)/60*policy['disk_gib_per_output_minute']) if needs_media or visual or voice else policy['minimum_disk_gib']
    def capacity():
        probe=root
        while not probe.exists():probe=probe.parent
        free=shutil.disk_usage(probe).free/2**30
        add('disk.capacity','PASS' if free>=disk_needed else 'FAIL','Free disk must cover the conservative scratch/output allowance.',{'free_gib':round(free,2),'estimated_required_gib':round(disk_needed,2)})
        if root.is_symlink():raise PermissionError('production root cannot be a symlink')
        with tempfile.NamedTemporaryFile(dir=probe):pass
        add('output.write','PASS','Output ancestor is writable; no existing file was overwritten.')
    guard('output.capacity',capacity)
    required_metrics={'wall_seconds'}
    if vision:required_metrics|={'vision_requests','input_tokens','output_tokens'}
    if commons or pixabay:required_metrics|={'api_requests','download_bytes'}
    finance=guard('budget.validation',lambda:_financial_checks(add,root,budget_usd,tenant,production_id,policy_path,pricing_path,required_metrics))
    if script is not None and (voice or commons or pixabay or vision):
        def permissions():
            registry=Providers();reviews=Reviews(root)
            providers=[]
            if voice:providers.extend(['kokoro-82m','kokoro-voice-bm_george' if script.get('voice','bm_george')=='bm_george' else 'kokoro-voice-unspecified'])
            if commons:providers.append('wikimedia')
            if pixabay:providers.append('pixabay')
            if vision:
                from compliance.registry import provider_id
                providers.append(provider_id(config.vision_model))
            for key in sorted(set(providers)):
                from compliance.reviews import provider_review
                from compliance.artifacts import issues as artifact_issues
                row=registry.get(key);review=provider_review(root,key,registry,context)
                issues=registry.issues(key,context,bool(review))
                if not issues:issues.extend(artifact_issues(row))
                if key in ('wikimedia','pixabay') and row['permissions']['automated_retrieval'] in ('unknown','prohibited'):issues.append('Automated retrieval permission is unresolved')
                verified=row.get('verification_date')
                if verified and (dt.datetime.now(dt.timezone.utc).date()-dt.date.fromisoformat(verified)).days>180:issues.append('Provider terms verification is stale')
                add('provider.'+key,'FAIL' if issues else 'PASS','; '.join(issues) or 'Applicable provider terms review exists; asset-level rights remain separate.')
        guard('provider.registry',permissions)
    if commons:add('api.wikimedia','PASS' if contact or os.environ.get('GILDED_ECHO_WIKIMEDIA_CONTACT') else 'FAIL','Identifying Wikimedia contact required before new retrieval.')
    if pixabay:add('api.pixabay','PASS' if settings.secret('PIXABAY_API_KEY') else 'FAIL','API credential presence checked; credentials are never reported.')
    if voice and script:
        cached=guard('model.kokoro_cache',lambda:local_model_files(script.get('voice','bm_george'))) or {}
        add('model.kokoro_cache','PASS' if cached and all(cached.values()) else 'FAIL','Kokoro weights/config/voice must already be cached. Preflight never downloads models.',cached)
    if vision:
        def ollama():
            import requests
            response=requests.get(config.ollama_host.rstrip('/')+'/api/tags',timeout=3);response.raise_for_status()
            names={r['name'] for r in response.json()['models']}
            add('model.vision_available','PASS' if config.vision_model in names else 'FAIL','Configured vision model must be present at its selected inference host.',{'requested_model':config.vision_model,'available':config.vision_model in names})
        guard('api.ollama',ollama)
    if script and benchmark and beats is not None:
        shorts=script.get('shorts',[])
        add('benchmark.shorts','PASS' if len(shorts)==policy['target_shorts'] else 'FAIL','Controlled documentary benchmark requires exactly the configured number of independently authored Shorts.',{'configured_target':policy['target_shorts'],'supplied':len(shorts)})
        missing=[s.get('slug') for s in shorts if not all((s.get('editorial') or {}).get(k) for k in ('hook','context','conclusion'))]
        add('benchmark.editorial','FAIL' if missing else 'PASS','Shorts require authored hooks, context and satisfying conclusions before production.',{'incomplete_shorts':missing})
        from manifests import research_problems
        problems=research_problems(script.get('research',[]))
        from compliance.provenance import public_url
        for claim in script.get('research',[]):
            if any(not isinstance(s,dict) or not public_url(s.get('url')) for s in claim.get('sources',[])):problems.append('Missing valid research source URL')
        add('benchmark.research','FAIL' if not script.get('research') or problems else 'PASS','Research citations/status/qualification checks support human fact-checking; they do not verify historical truth.',{'problems':problems})
    if script and 'render' in stages and 'visuals' not in stages:
        for name in ('timeline.json','narration.wav','visuals/picks.json'):
            add('input.'+name,'PASS' if (root/name).is_file() else 'FAIL','Render-only execution requires its existing upstream checkpoint.')
        def selected_assets():
            picks=json.loads((root/'visuals/picks.json').read_text())
            for key,pick in picks.items():
                path=Path(pick.get('local_path') or '')
                if not path.is_absolute():path=root/path
                if not path.is_file() or path.is_symlink():raise ValueError('selected visual file missing or unsafe')
            add('input.visual_assets','PASS','Selected visual files exist; renderer cache signatures still determine reuse.')
        if (root/'visuals/picks.json').exists():guard('input.visual_assets',selected_assets)
        if (root/'narration.wav').exists():
            def narration_header():
                import soundfile
                info=soundfile.info(root/'narration.wav')
                add('input.narration_audio','PASS' if info.frames>0 and info.samplerate>0 else 'FAIL','Narration checkpoint has a readable nonempty audio stream.')
            guard('input.narration_audio',narration_header)
    return _finish(checks,script,root,stages,config,duration,finance,benchmark,context)


def _finish(checks,script,root,stages,config,duration,finance,benchmark,context):
    from production.security import redact
    failed=any(c['status']=='FAIL' for c in checks)
    try:script_sha=digest(script) if script else None
    except (ValueError,TypeError):script_sha=None
    return redact({'schema_version':1,'checked_at':dt.datetime.now(dt.timezone.utc).isoformat(),'status':'NOT_READY' if failed else 'READY' if script else 'ENVIRONMENT_CHECKED',
        'can_start_production':not failed and script is not None,'environment_only':script is None,'benchmark':benchmark,
        'compliance_context':context,
        'script_sha256':script_sha,'profile':config.profile,'export_quality':config.export_quality,'stages':stages,
        'resource_limits':asdict(settings.resources(config)),'estimated_media_seconds':duration,'resource_estimate_basis':'Policy assumptions and word count; existing timeline when available. Not a processing-time prediction.',
        'production_budget_usd':finance[1] if finance else None,'checks':checks,'failed_checks':[c['id'] for c in checks if c['status']=='FAIL'],
        'notice':'Preflight is a point-in-time engineering check, not legal clearance, factual/editorial approval or a spending reservation. Atomic operation admission still applies.'})


def require(script,root,stages,**kwargs):
    report=evaluate(script,root,stages,**kwargs)
    atomic_json(Path(root)/'preflight_report.json',report)
    if not report['can_start_production']:raise PreflightFailure('Critical preflight checks failed: '+', '.join(report['failed_checks'])+'. See preflight_report.json; completed work is preserved.')
    return report


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--script',type=Path);parser.add_argument('--environment-only',action='store_true')
    parser.add_argument('--root',type=Path);parser.add_argument('--stages',default='voice,visuals,review,render,kit,shorts,package,qa')
    parser.add_argument('--profile',choices=settings.PUBLIC_PROFILES,default='balanced');parser.add_argument('--budget-usd')
    parser.add_argument('--benchmark',action='store_true');parser.add_argument('--contact');parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if not args.script and not args.environment_only:parser.error('supply the user-authorized --script or explicitly select --environment-only')
    if args.script and args.environment_only:parser.error('choose script preflight or environment-only checks')
    from dataclasses import replace
    config=replace(settings.get(),profile=args.profile)
    script=json.loads(args.script.read_text()) if args.script else None
    root=args.root or config.output_root/(script.get('slug','production') if script else 'unassigned-preflight')
    report=evaluate(script,root,args.stages.split(','),config=config,budget_usd=args.budget_usd,contact=args.contact,benchmark=args.benchmark)
    if args.out:atomic_json(args.out,report)
    print(json.dumps(report,indent=2))
    return 1 if report['failed_checks'] else 0


if __name__=='__main__':raise SystemExit(main())

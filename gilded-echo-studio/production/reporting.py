"""Evidence-only production manifests, performance and quality-report aliases."""
import datetime as dt
import json
import os
from pathlib import Path

from compliance.provenance import atomic_json,checksum,digest
from production.security import redact


def _read(path,default):
    try:return json.loads(Path(path).read_text())
    except FileNotFoundError:return default


def write(script,root,production_id=None):
    root=Path(root);production_id=production_id or script.get('slug','production')
    log=_read(root/'production_log.json',[])
    controlled=_read(root/'.gilded_echo/controlled_run.json',{})
    run_id=controlled.get('id') or os.environ.get('GILDED_ECHO_CONTROLLED_RUN_ID')
    selected=[r for r in log if r.get('run_id')==run_id] if run_id else log
    sessions=controlled.get('sessions',[])
    import encoding,usage
    encodes=encoding.read_encode_log(root/'encodes.jsonl')
    cost=_read(root/'cost_report.json',None)
    report={'schema_version':1,'production_id':production_id,'created_at':dt.datetime.now(dt.timezone.utc).isoformat(),
        'script_sha256':digest(script),'run_id':run_id,'status':controlled.get('status','observed_stage_history'),
        'cumulative_measured_stage_seconds':round(sum(r.get('seconds',0) for r in selected),3),
        'total_production_seconds':sum(s.get('elapsed_seconds',0) for s in controlled.get('sessions',[])) if controlled.get('sessions') else None,
        'duration_basis':'Controlled runner sessions, including failure/retry time; stage history is reported separately.',
        'stage_attempts':[{k:r[k] for k in ('step','status','seconds','cpu_seconds','peak_rss_mb','profile','resources','run_id') if k in r} for r in selected],
        'cpu_seconds':round(sum(s.get('cpu_seconds',0) for s in sessions),3) if sessions else round(sum(r.get('cpu_seconds',0) for r in selected),3) if selected else None,
        'stage_cpu_seconds':round(sum(r.get('cpu_seconds',0) for r in selected),3) if selected else None,
        'peak_memory_mb':max([r.get('peak_rss_mb',0) for r in selected]+[s.get('resources',{}).get('peak_rss_mb',0) for s in sessions],default=None),
        'gpu':{'peak_device_percent':max((r.get('resources',{}).get('peak_gpu_percent') for r in selected if r.get('resources',{}).get('peak_gpu_percent') is not None),default=None),
               'processing_seconds':None,'scope':'Device-wide sampled utilization when observable; not attributable GPU billing time or VideoToolbox media-engine occupancy.'},
        'encoding':{'observed_log_entries':len(encodes),'observed_video_encoder_passes':sum(r.get('stage')!='mux' for r in encodes),
            'stream_copy_muxes':sum(r.get('stage')=='mux' for r in encodes),'encoded_media_seconds':sum(r.get('seconds',0) for r in encodes if r.get('stage')!='mux'),
            'basis':'All recorded encode events in this production folder, including previous attempts; generation depth is not inferred.'},
        'storage_bytes':usage.storage(root),'usage_and_costs':None,
        'baseline_comparison':{'available':False,'reason':'No identical authorized documentary input/cache/environment baseline was supplied. No historical benchmark was invented.'},
        'limitations':['External inference servers may run outside the sampled Python process tree.',
            'Historical logs without resource samples remain incomplete; absent measurements are null.',
            'Factual accuracy, narrative strength, voice consent and commercial rights require evidence-backed human review.']}
    if cost:
        # Preserve the authority's distinctions. Missing total/actual/cloud coverage remains null.
        report['usage_and_costs']={key:cost.get(key) for key in ('coverage_complete','known_cost_subtotal_usd','total_production_cost_usd',
            'cost_per_completed_video_minute_usd','cost_per_documentary_package_usd','estimated_cloud_execution_usd',
            'actual_provider_reported_usd','actual_cloud_execution_usd','cost_by_stage','cost_by_provider','cost_of_failed_attempts_usd',
            'cache_savings','usage_totals','usage_by_operation_kind','local_execution_resource_consumption','outstanding_operations')}
        report['cost_report']='cost_report.json'
        kinds=cost.get('usage_by_operation_kind',{})
        report['external_api_requests']=cost.get('usage_totals',{}).get('api_requests')
        report['ai_inference_usage']={k:v for k,v in kinds.items() if k in ('llm','vision','narration','transcription','image_generation','video_generation')}
        report['cache_hit_rates']={}
        for kind in ('llm','vision','narration'):
            hits=sum(r.get('avoided_kind')==kind for r in cost.get('cache_savings',[]))
            calls=kinds.get(kind,{}).get('events',0)
            report['cache_hit_rates'][kind]={'cache_hits':hits,'new_calls':calls,'rate':hits/(hits+calls) if hits+calls else None,
                'scope':'Observed metered calls and cache events; historical unmetered inference is excluded.'}
    atomic_json(root/'performance_report.json',redact(report))
    qa=_read(root/'qa/qa_report.json',None)
    quality={'schema_version':1,'production_id':production_id,'script_sha256':digest(script),
        'status':qa['status'] if qa else 'NOT_EVALUATED','automated_report':'qa/qa_report.json' if qa else None,
        'automated_checks':qa,'human_editorial_approval':False,
        'editorial_dimensions_requiring_review':['historical accuracy','original editorial analysis','narrative coherence','opening hook','audience engagement',
            'visual relevance','cinematic quality','visual variety','human character representation','narration quality','subtitle transcription accuracy',
            'music balance','Shorts standalone hook/context/conclusion','thumbnail quality','copyright and research provenance'],
        'notice':'Script scores/status labels are author assertions. Automated checks do not constitute historical verification, editorial approval or predicted engagement.'}
    atomic_json(root/'quality_report.json',redact(quality))
    names=['performance_report.json','cost_report.json','quality_report.json','compliance_report.json','publishing_manifest.json']
    reports=[{'name':name,'sha256':checksum(root/name) if (root/name).is_file() else None,'available':(root/name).is_file()} for name in names]
    outputs=[]
    for path in [*root.glob('*.mp4'),*(root/'shorts').glob('*.mp4')]:
        if path.is_file() and not path.is_symlink():outputs.append({'name':path.relative_to(root).as_posix(),'sha256':checksum(path),'bytes':path.stat().st_size})
    manifest={'schema_version':1,'production_id':production_id,'financial_production_id':cost.get('production_id') if cost else None,'script_sha256':digest(script),'title':script.get('title'),
        'status':'reports_complete' if all(r['available'] for r in reports) else 'reports_incomplete','outputs':outputs,'reports':reports,
        'execution_profile':os.environ.get('GILDED_ECHO_PROFILE','balanced'),'production_budget_usd':os.environ.get('GILDED_ECHO_PRODUCTION_BUDGET_USD'),
        'benchmark_run_id':run_id,'completed_stages':controlled.get('completed_stages',[]),'published':False,'legal_clearance':False,
        'report_completeness_is_not_editorial_or_commercial_clearance':True}
    atomic_json(root/'production_manifest.json',redact(manifest))
    return manifest

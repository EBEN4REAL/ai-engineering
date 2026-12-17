"""Run only a user-selected documentary under a finite budget, preserving stages.

No topic selection, model downloads, legal approvals or publication are performed.
"""
import argparse
from dataclasses import replace
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager

from compliance.provenance import atomic_json,checksum,digest
from production.preflight import require
from production.preflight import PreflightFailure
import settings

STAGES=['voice','visuals','review','render','kit','shorts','package','qa']


@contextmanager
def runner_lock(root):
    import fcntl
    path=root/'.gilded_echo/benchmark_runner.lock';path.parent.mkdir(parents=True,exist_ok=True)
    with open(path,'a') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise PreflightFailure('A controlled benchmark already owns this production') from None
        yield


def stage_outputs(stage,root,script):
    names={'voice':['timeline.json','narration.wav','captions.srt'],'visuals':['visuals/picks.json'],
        'review':[],'render':[script['slug']+'.mp4','render/visuals.mp4'],
        'kit':['youtube_upload.md','captions.vtt','attribution.json'],'shorts':[],
        'package':[],'qa':['qa/qa_report.json']}[stage]
    paths=[root/n for n in names]
    if stage=='visuals':
        for pick in json.loads((root/'visuals/picks.json').read_text()).values():
            path=Path(pick.get('local_path') or '')
            paths.append(path if path.is_absolute() else root/path)
    if stage=='shorts':paths.extend(root/'shorts'/f'{n:02d}_{s["slug"]}.mp4' for n,s in enumerate(script['shorts'],1))
    if stage=='package':paths.extend([*root.glob('thumbnails/*.jpg'),*root.glob('shorts/thumbnails/*.jpg'),*root.glob('shorts/*.srt'),*root.glob('shorts/*.vtt')])
    if stage=='review':paths.extend(root.glob('review/*.jpg'))
    if stage=='package' and (len(list(root.glob('thumbnails/*.jpg')))<2 or len(list(root.glob('shorts/*.srt')))<len(script['shorts'])):
        raise RuntimeError('Package is missing required cover/subtitle derivatives')
    missing=[p.name for p in paths if not p.is_file() or p.is_symlink()]
    if missing:raise RuntimeError('Stage returned without required outputs: '+', '.join(missing))
    return {p.relative_to(root).as_posix():checksum(p) for p in paths}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--script',type=Path,required=True);parser.add_argument('--budget-usd',required=True)
    parser.add_argument('--profile',choices=settings.PUBLIC_PROFILES,default='balanced');parser.add_argument('--contact')
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    config=replace(settings.get(),profile=args.profile);script=json.loads(args.script.read_text())
    from production.preflight import _configuration
    _configuration(script)
    root=config.output_root/script['slug'];root.mkdir(parents=True,exist_ok=True)
    try:
        with runner_lock(root):return execute(args,config,script,root,parser)
    except PreflightFailure as exc:
        print(str(exc),file=sys.stderr);return 2


def execute(args,config,script,root,parser):
    state_path=root/'.gilded_echo/controlled_run.json'
    # Subjective assessment can change after playback; production-affecting inputs cannot.
    signature=digest({'script':{k:v for k,v in script.items() if k!='editorial_review'},'profile':args.profile,'budget':args.budget_usd,'encoder':config.encoder,
        'quality':config.export_quality,'codec':config.final_codec,'threads':config.threads,'workers':config.workers})
    if state_path.exists():
        state=json.loads(state_path.read_text())
        if not args.resume:parser.error('an existing benchmark is preserved; use --resume with unchanged inputs')
        if state['signature']!=signature:parser.error('benchmark inputs/configuration changed; preserve this run and use a separately authorized production configuration')
        if state.get('inflight'):parser.error('previous stage outcome is ambiguous; reconcile financial/process state before retrying')
        review_sha=digest(script.get('editorial_review',{}))
        if state.get('editorial_review_sha256')!=review_sha:
            state['completed_stages']=[s for s in state['completed_stages'] if s!='qa'];state['stage_outputs'].pop('qa',None)
            state.setdefault('assessment_updates',[]).append({'at':dt.datetime.now(dt.timezone.utc).isoformat(),'sha256':review_sha})
            state['editorial_review_sha256']=review_sha
        for stage,files in state['stage_outputs'].items():
            if any(not (root/name).is_file() or checksum(root/name)!=sha for name,sha in files.items()):parser.error('completed output changed; do not reuse this benchmark checkpoint')
    else:
        if args.resume:parser.error('there is no controlled benchmark checkpoint to resume')
        state={'schema_version':1,'id':uuid.uuid4().hex,'signature':signature,'completed_stages':[],'stage_outputs':{},'sessions':[],
            'editorial_review_sha256':digest(script.get('editorial_review',{})),
            'created_at':dt.datetime.now(dt.timezone.utc).isoformat(),'cache_condition':'Existing caches preserved; actual reuse is metered, not assumed cold.'}
    pending=[s for s in STAGES if s not in state['completed_stages']]
    if pending:require(script,root,pending,config=config,budget_usd=args.budget_usd,contact=args.contact,benchmark=True)
    environment={**os.environ,'GILDED_ECHO_PROFILE':args.profile,'GILDED_ECHO_PRODUCTION_BUDGET_USD':args.budget_usd,
        'GILDED_ECHO_CONTROLLED_BENCHMARK':'1','GILDED_ECHO_CONTROLLED_RUN_ID':state['id'],'GILDED_ECHO_COMPLIANCE_CONTEXT':'commercial_content'}
    import monitor,resource
    start=time.monotonic();state['status']='running';atomic_json(state_path,state)
    cpu_start=sum(r.ru_utime+r.ru_stime for r in (resource.getrusage(resource.RUSAGE_SELF),resource.getrusage(resource.RUSAGE_CHILDREN)))
    watch=monitor.Monitor(interval=2);watch.__enter__()
    code=0
    try:
        from production.execution import LocalExecution
        for stage in STAGES:
            if stage in state['completed_stages']:continue
            state['inflight']=stage;atomic_json(state_path,state)
            command=[sys.executable,str(settings.PROJECT_ROOT/'studio.py'),str(args.script.resolve()),stage,'--profile',args.profile,'--budget-usd',args.budget_usd]
            if args.contact:command+=['--contact',args.contact]
            code=LocalExecution().run(command,environment=environment,cwd=settings.PROJECT_ROOT,
                timeout=int(json.loads(Path(os.environ.get('GILDED_ECHO_FINANCIAL_POLICY') or settings.PROJECT_ROOT/'config/financial_policy.v1.json').read_text())['max_stage_seconds'])+60,
                check_control=lambda:None,progress=lambda line:None,log_path=root/'.gilded_echo'/f'benchmark-{stage}.log',on_start=None)
            state['inflight']=None
            if code:
                state['status']='stopped';state['failed_stage']=stage;break
            state['stage_outputs'][stage]=stage_outputs(stage,root,script)
            state['completed_stages'].append(stage);atomic_json(state_path,state)
        else:state['status']='completed_for_human_review'
    except KeyboardInterrupt:
        state['status']='cancelled';code=130
        # LocalExecution confirms owned subprocess termination; uncertain provider
        # charges still remain reserved in the existing financial authority.
        state['inflight']=None
    except Exception as exc:
        state['status']='stopped';state['error_type']=type(exc).__name__;code=1
    finally:
        watch.__exit__(None,None,None)
        cpu_end=sum(r.ru_utime+r.ru_stime for r in (resource.getrusage(resource.RUSAGE_SELF),resource.getrusage(resource.RUSAGE_CHILDREN)))
        state['sessions'].append({'elapsed_seconds':round(time.monotonic()-start,3),'cpu_seconds':round(cpu_end-cpu_start,3),
            'resources':watch.summary(),'finished_at':dt.datetime.now(dt.timezone.utc).isoformat(),'exit_code':code,
            'scope':'Runner plus owned child stages; final runner report assembly excluded, external model-server CPU not attributable.'})
        atomic_json(state_path,state)
        from production.reporting import write
        write(script,root)
    print(json.dumps({'production_id':script['slug'],'status':state['status'],'completed_stages':state['completed_stages'],
        'report':str(root/'production_manifest.json'),'published':False},indent=2))
    return code


if __name__=='__main__':raise SystemExit(main())

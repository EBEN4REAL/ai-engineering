"""Reproducible six-second original render; no model download or external APIs.

python -m production.smoke --state output/cloud-smoke
Uses a new isolated control/finance state and synthetic original media.
"""
import argparse
import json
from pathlib import Path

from production.contracts import Principal,ProductionRequest,StageSpec
from production.control import ControlPlane
from production.jobs import JobStore
from production.storage import ArtifactStore,LocalStorage
from production.worker import Worker,WorkerConfig


def prepare(state,environment='local',saas=False,with_package=False):
    import numpy as np
    import soundfile as sf
    from PIL import Image
    state=Path(state).resolve()
    jobs=JobStore(state/'jobs.sqlite3')
    artifacts=ArtifactStore(state/'artifacts.sqlite3',LocalStorage(state/'objects',b'local-smoke-not-a-service-secret-32'))
    principal=Principal('smoke','local-test',frozenset({'admin','platform:admin'}))
    workspace=None
    if saas:
        import time
        from production.tenancy import TenantAccess
        from production.credits import Entitlements,PlanRegistry
        from production.control import StoredSubscriptions
        access=TenantAccess(jobs)
        workspace=access.provision(principal,'smoke','Synthetic render test','local-test')
        entitlements=Entitlements(jobs,StoredSubscriptions(jobs))
        plan=PlanRegistry(Path(__file__).resolve().parents[1]/'config/subscription_plans.example.json').get('local_demo')
        start=int(time.time());end=start+86400
        entitlements.ledger.assign(principal,'smoke',plan,interval='monthly',start=start,end=end,reason='Original six-second local fixture')
        entitlements.ledger.cycle(principal,'smoke',start=start,end=end,reference='synthetic-render',reason='Noncash local test allowance')
        service=ControlPlane(jobs,artifacts,entitlements,access=access)
    else:
        service=ControlPlane(jobs,artifacts)
    project=service.create_project(principal,'Infrastructure smoke test',workspace)
    script={'title':'Original infrastructure verification','chapters':[{'title':'Test','beats':[
        {'text':'This is an original infrastructure test.','visual':{'graphic':{'type':'statement','lines':['INFRASTRUCTURE TEST']}}}]}]}
    stages=[StageSpec('render',timeout_seconds=300)]
    if with_package:stages.append(StageSpec('package',timeout_seconds=120))
    request=ProductionRequest(project,script,stages,environment=environment,profile='eco',reserved_output_seconds=10 if saas else None)
    job=service.create_production(principal,request)['id']
    seed=state/'seed'/job
    seed.mkdir(parents=True)
    (seed/'timeline.json').write_text(json.dumps({'total':6.0,'beats':[
        {'index':0,'chapter':0,'start':0.0,'speech_end':4.0,'end':6.0,'text':script['chapters'][0]['beats'][0]['text']}]}))
    (seed/'captions.srt').write_text('1\n00:00:00,400 --> 00:00:04,500\nOriginal infrastructure test.\n\n')
    sf.write(seed/'narration.wav',np.sin(np.arange(6*24000)*2*np.pi*220/24000).astype(np.float32)*0.02,24000)
    (seed/'beat_0000.json').write_text(json.dumps({'key':'original-test','words':[{'text':'Original','start':0.0,'end':1.0},
        {'text':'infrastructure','start':1.0,'end':2.5},{'text':'test.','start':2.5,'end':4.0}]}))
    Image.new('RGB',(1920,1080),(24,20,12)).save(seed/'poster.jpg')
    (seed/'picks.json').write_text(json.dumps({'0':{'id':'original-test','kind':'graphic','provider':'Graphic',
        'title':'Original test','source':'','artist':'Gilded Echo original test','license':'original',
        'local_path':'artifact://production/visuals/assets/poster.jpg','backdrop':None,
        'graphic':{'type':'statement','lines':['INFRASTRUCTURE TEST']}}}))
    for name,filename in [('production/timeline.json','timeline.json'),('production/captions.srt','captions.srt'),
        ('production/narration.wav','narration.wav'),('production/beats/beat_0000.json','beat_0000.json'),
        ('production/visuals/assets/poster.jpg','poster.jpg'),('production/visuals/picks.json','picks.json')]:
        artifacts.put('smoke',job,name,seed/filename,kind='checkpoint')
    return jobs,artifacts,job


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path,required=True)
    parser.add_argument('--environment',default='local')
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--saas',action='store_true',help='Also exercise workspace authorization and noncash output credits')
    parser.add_argument('--package',action='store_true',help='Also prepare missing cover images and multi-platform metadata without reencoding the master')
    args=parser.parse_args()
    jobs,artifacts,key=prepare(args.state,args.environment,args.saas,args.package)
    if not args.prepare_only:
        config=WorkerConfig(args.state,args.state/'finance/ledger.sqlite3',args.environment,
            trusted_environment={'GILDED_ECHO_ENCODER':'software','GILDED_ECHO_FINANCIAL_POLICY':str(Path(__file__).resolve().parents[1]/'config/financial_policy.benchmark.v1.json')})
        Worker(jobs,artifacts,config).run()
    row=jobs.get(key)
    result={'job_id':key,'state':row['state'],'progress':row['progress'],
            'artifacts':len(artifacts.list('smoke',key)),'error':row['error']}
    if args.saas:
        from production.credits import CreditLedger
        result['subscription_usage']=CreditLedger(jobs).summary(Principal('smoke','local-test',frozenset({'admin'})))
    print(json.dumps(result,indent=2))
    if not args.prepare_only and row['state']!='awaiting_approval':
        raise SystemExit('worker smoke test did not reach review')


if __name__=='__main__':
    main()

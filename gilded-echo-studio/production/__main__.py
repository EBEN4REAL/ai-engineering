"""Local control/worker CLI. Nothing here provisions cloud infrastructure."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import socket

from production.contracts import Principal,ProductionRequest,StageSpec
from production.control import ControlPlane,StoredSubscriptions
from production.jobs import JobStore
from production.storage import ArtifactStore,LocalStorage,S3Storage
from production.worker import Worker,WorkerConfig


def components(state,storage='local'):
    state=Path(state).resolve()
    jobs=JobStore(state/'jobs.sqlite3')
    if storage=='s3':
        backend=S3Storage(os.environ['GILDED_ECHO_S3_BUCKET'],endpoint_url=os.environ.get('GILDED_ECHO_S3_ENDPOINT'))
    else:
        signing_file=os.environ.get('GILDED_ECHO_DOWNLOAD_SIGNING_KEY_FILE')
        signing=Path(signing_file).read_text().strip() if signing_file else os.environ.get('GILDED_ECHO_DOWNLOAD_SIGNING_KEY')
        backend=LocalStorage(state/'objects',signing.encode() if signing else None)
    artifacts=ArtifactStore(state/'artifacts.sqlite3',backend)
    def guard(job_id):
        from costs.ledger import Ledger,FinancialStop
        from costs import runtime
        book=runtime.ledger()
        with book.connect() as db:
            row=db.execute('SELECT state FROM productions WHERE id=?',(job_id,)).fetchone()
            pending=db.execute("SELECT count(*) FROM reservations WHERE production=? AND status IN ('pending','uncertain')",(job_id,)).fetchone()[0]
        if pending or (row and row['state']=='blocked'):
            raise FinancialStop('Financial authority must reconcile outstanding exposure and authorize resume first')
    from production.tenancy import TenantAccess
    from production.credits import Entitlements
    from production.security import SQLiteRateLimiter
    rate_file=os.environ.get('GILDED_ECHO_RATE_LIMITS_FILE')
    limiter=SQLiteRateLimiter(jobs,json.loads(Path(rate_file).read_text())) if rate_file else None
    from compliance.reports import PublicationGate
    return jobs,artifacts,ControlPlane(jobs,artifacts,subscription=Entitlements(jobs,StoredSubscriptions(jobs)),
        resume_guard=guard,access=TenantAccess(jobs),rate_limiter=limiter,publication_gate=PublicationGate(artifacts))


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    for name in ('project','create','get','list','cancel','pause','resume','work','recover','artifacts','purge','subscription','cache-prune'):
        command=sub.add_parser(name)
        command.add_argument('--state',type=Path,default=Path('output/control'))
        command.add_argument('--tenant',default='local')
        command.add_argument('--storage',choices=('local','s3'),default='local')
        if name in ('get','cancel','pause','resume','artifacts'):
            command.add_argument('job')
        if name=='project':
            command.add_argument('name')
            command.add_argument('--workspace')
        if name=='resume':
            command.add_argument('--approve',action='store_true')
        if name=='create':
            command.add_argument('--project',required=True)
            command.add_argument('--script',type=Path,required=True)
            command.add_argument('--stages',default='voice,visuals,review,render,kit,shorts,package,qa')
            command.add_argument('--environment',default='local',choices=('local','docker','linux-cpu','cloud-cpu','gpu','hosted'))
            command.add_argument('--profile',default='balanced',choices=('eco','balanced','performance'))
            command.add_argument('--budget',default='1.00')
            command.add_argument('--idempotency-key')
            command.add_argument('--reserve-seconds',type=int)
            command.add_argument('--premium-credits',type=int,default=0)
        if name=='work':
            command.add_argument('--environment',default='local',choices=('local','docker','linux-cpu','cloud-cpu','gpu','hosted'))
            command.add_argument('--resources',default='cpu,hosted')
            command.add_argument('--idle-seconds',type=float,default=0)
            command.add_argument('--max-jobs',type=int,default=1)
            command.add_argument('--keep-workspace',action='store_true')
        if name=='subscription':
            command.add_argument('--inactive',action='store_true')
            command.add_argument('--budget',default='1.00')
            command.add_argument('--monthly-productions',type=int,default=1)
            command.add_argument('--reason',required=True)
        if name=='cache-prune':
            command.add_argument('--days',type=int,default=7)
            command.add_argument('--apply',action='store_true')
        if name=='purge':
            command.add_argument('--apply',action='store_true')
    args=parser.parse_args(argv)
    jobs,artifacts,service=components(args.state,args.storage)
    principal=Principal(args.tenant,'trusted-local-operator',frozenset({'admin','platform:admin'}))
    if args.command=='project':
        result={'project_id':service.create_project(principal,args.name,args.workspace)}
    elif args.command=='create':
        request=ProductionRequest(args.project,json.loads(args.script.read_text()),[StageSpec(name) for name in args.stages.split(',')],
                                  environment=args.environment,profile=args.profile,budget_usd=args.budget,
                                  reserved_output_seconds=args.reserve_seconds,premium_credits=args.premium_credits)
        result=service.create_production(principal,request,args.idempotency_key)
    elif args.command=='get':
        result=service.retrieve(principal,args.job)
    elif args.command=='list':
        result=service.list_productions(principal)
    elif args.command=='cancel':
        result=service.cancel(principal,args.job)
    elif args.command=='pause':
        result=service.pause(principal,args.job)
    elif args.command=='resume':
        result=service.resume(principal,args.job,args.approve)
    elif args.command=='recover':
        result={'recovery_required':jobs.recover_expired(os.environ.get('GILDED_ECHO_WORKER_NODE_ID') or socket.gethostname())}
    elif args.command=='artifacts':
        result=service.artifacts_list(principal,args.job)
    elif args.command=='subscription':
        service.subscription.legacy.update(principal,args.tenant,active=not args.inactive,max_budget_usd=args.budget,
                                    monthly_productions=args.monthly_productions,reason=args.reason)
        result={'tenant':args.tenant,'subscription':'updated'}
    elif args.command=='cache-prune':
        import time
        from production.contracts import identifier
        identifier(args.tenant)
        if args.days<1:
            parser.error('cache retention must be at least one day')
        with jobs.transaction() as db:
            if db.execute("SELECT count(*) FROM jobs WHERE tenant=? AND state='running'",(args.tenant,)).fetchone()[0]:
                parser.error('cache cleanup waits until tenant jobs are quiescent')
            root=args.state.resolve()/'cache'/args.tenant
            paths=[p for p in root.rglob('*') if p.is_file() and not p.is_symlink() and not p.name.endswith('.lock') and p.stat().st_mtime<time.time()-args.days*86400]
            result={'candidates':len(paths),'bytes':sum(p.stat().st_size for p in paths),'applied':args.apply}
            if args.apply:
                for path in paths:
                    path.unlink()
    elif args.command=='purge':
        if not args.apply:
            result={'note':'Dry run: pass --apply to delete expired artifacts for this tenant.'}
        else:
            result={'removed':artifacts.purge_expired(args.tenant)}
    else:
        if args.max_jobs<1 or args.idle_seconds<0:
            parser.error('worker duration/job count must be bounded and nonnegative')
        finance=Path(os.environ.get('GILDED_ECHO_FINANCE_DB','output/finance/ledger.sqlite3')).resolve()
        if finance in (jobs.path.resolve(),artifacts.path.resolve()):
            parser.error('finance and control schemas require separate database files')
        trusted={k:v for k,v in os.environ.items() if k.startswith('GILDED_ECHO_') and k not in
                 ('GILDED_ECHO_FINANCE_PRODUCTION','GILDED_ECHO_FINANCE_JOB','GILDED_ECHO_FINANCE_STAGE','GILDED_ECHO_PRODUCTION_ID','GILDED_ECHO_TENANT_ID')}
        config=WorkerConfig(args.state,finance,args.environment,tuple(args.resources.split(',')),keep_workspace=args.keep_workspace,trusted_environment=trusted)
        result={'jobs_processed':Worker(jobs,artifacts,config).run(args.idle_seconds,args.max_jobs)}
    print(json.dumps(result,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

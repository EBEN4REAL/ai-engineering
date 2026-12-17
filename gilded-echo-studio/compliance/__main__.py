"""Local audit/review commands. Reviews require the production filesystem owner."""
import argparse
import json
import os
from pathlib import Path
import time

from compliance.provenance import digest
from compliance.registry import Registry
from compliance.reports import build,build_safe
from compliance.reviews import Reviews


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    inv=sub.add_parser('inventory');inv.add_argument('--out',type=Path,required=True)
    audit=sub.add_parser('audit-local');audit.add_argument('--out',type=Path,required=True)
    sub.add_parser('registry')
    register=sub.add_parser('register-asset')
    for name in ('root','file','evidence-file'):register.add_argument('--'+name,type=Path,required=True)
    for name in ('provider','creator','license'):register.add_argument('--'+name,required=True)
    register.add_argument('--source-url');register.add_argument('--license-url')
    for name in ('report','review'):
        command=sub.add_parser(name)
        command.add_argument('--root',type=Path,required=True)
        command.add_argument('--script',type=Path)
        if name=='review':
            command.add_argument('--scope',required=True)
            command.add_argument('--fingerprint')
            command.add_argument('--actor',required=True)
            command.add_argument('--reason',required=True)
            command.add_argument('--evidence',action='append',required=True)
            command.add_argument('--expires-days',type=int,default=30)
            command.add_argument('--representation',choices=('archival','illustrative','reenactment','synthetic','programmatic','not_applicable'))
            command.add_argument('--revoke',action='store_true')
    for name in ('checkout-job','commit-job'):
        command=sub.add_parser(name)
        command.add_argument('--state',type=Path,required=True)
        command.add_argument('--tenant',required=True)
        command.add_argument('--job',required=True)
        command.add_argument('--workspace',type=Path,required=True)
    args=parser.parse_args()
    if args.command=='inventory':
        from compliance.inventory import collect
        result=collect(args.out)
    elif args.command=='audit-local':
        from compliance.audit import local_inventory
        result=local_inventory(args.out)
    elif args.command=='register-asset':
        from compliance.provenance import register_asset
        result=register_asset(args.root,args.file,provider=args.provider,source_url=args.source_url,
            creator=args.creator,license=args.license,license_url=args.license_url,evidence_file=args.evidence_file)
    elif args.command=='registry':
        registry=Registry()
        result={'version':registry.data['version'],'sha256':registry.digest,'providers':registry.data['providers']}
    elif args.command in ('report','review'):
        script_path=args.script or args.root/'script.json'
        script=json.loads(script_path.read_text())
        binding=None
        production_id=None
        checkout=args.root.parent/'compliance_checkout.json'
        if checkout.is_file():
            checkout_data=json.loads(checkout.read_text())
            binding=checkout_data['script_sha256'];production_id=checkout_data['job']
        report=build_safe(script,args.root,production_id,binding_script_sha256=binding)
        if args.command=='review':
            fingerprint=args.fingerprint
            if not fingerprint:
                if args.scope.startswith('provider:'):fingerprint=Registry().fingerprint(args.scope[len('provider:'):])
                elif args.scope in ('research','originals'):fingerprint=report[args.scope+'_review_fingerprint']
                elif args.scope=='disclosure':fingerprint=report['ai_disclosure_recommendations']['review_fingerprint']
                else:
                    for asset in [*report.get('assets',[]),*report.get('music_licensing',[]),*report.get('voice_licensing',[])]:
                        if asset.get('review_scope')==args.scope:fingerprint=asset['review_fingerprint']
                    for row in report.get('runtime_dependencies',[]):
                        if row.get('review_scope')==args.scope:fingerprint=row['review_fingerprint']
            if not fingerprint:parser.error('scope is absent from the current compliance report')
            Reviews(args.root).record(args.scope,fingerprint,report['context'],actor=args.actor,reason=args.reason,
                evidence=args.evidence,expires=time.time()+args.expires_days*86400,representation=args.representation,revoked=args.revoke)
            report=build_safe(script,args.root,production_id,binding_script_sha256=binding)
        result={'status':report['status'],'report':str(args.root/'compliance_report.json'),
                'unresolved':len(report['unresolved_compliance_concerns']),'legal_clearance':False}
    else:
        from production.__main__ import components
        from production.contracts import Principal
        from production.worker import Worker,WorkerConfig
        jobs,artifacts,service=components(args.state)
        identity=Principal(args.tenant,'trusted-local-compliance-operator',frozenset({'admin','platform:admin'}))
        job=jobs.get(args.job,identity.tenant_id)
        worker=Worker(jobs,artifacts,WorkerConfig(args.state,args.state/'finance/ledger.sqlite3'))
        workspace=args.workspace.resolve()
        if args.command=='checkout-job':
            if workspace.exists():parser.error('checkout requires a new private workspace; existing work is never overwritten')
            workspace.mkdir(parents=True,mode=0o700)
            path=worker._hydrate(job,workspace)
            # Keep the same immutable authoring configuration for subsequent review.
            (workspace/'production/script.json').write_text(path.read_text())
            (workspace/'compliance_checkout.json').write_text(json.dumps({'job':job['id'],'tenant':job['tenant'],'script_sha256':digest(job['config']['script'])}))
            report=build_safe(json.loads(path.read_text()),workspace/'production',job['id'],binding_script_sha256=digest(job['config']['script']))
            result={'workspace':str(workspace),'status':report['status'],'review_root':str(workspace/'production')}
        else:
            from production.portability import resolve_inputs
            from compliance.provenance import checksum
            metadata=json.loads((workspace/'compliance_checkout.json').read_text())
            if metadata!={'job':job['id'],'tenant':job['tenant'],'script_sha256':digest(job['config']['script'])}:
                raise ValueError('checkout identity mismatch')
            expected=resolve_inputs(dict(job['config']['script'],slug='production'),workspace/'inputs')
            if json.loads((workspace/'request.json').read_text())!=expected or json.loads((workspace/'production/script.json').read_text())!=expected:
                raise ValueError('production configuration changed; create a new job instead')
            with jobs.transaction() as db:
                current=db.execute('SELECT state FROM jobs WHERE id=? AND tenant=?',(job['id'],job['tenant'])).fetchone()
                if current['state'] not in ('awaiting_approval','paused','failed','cancelled'):raise ValueError('stop the job before committing compliance evidence')
                for row in artifacts.list(job['tenant'],job['id']):
                    if row['kind']=='deliverable':
                        path=workspace/row['name']
                        if not path.is_file() or checksum(path)!=row['sha256']:raise ValueError('deliverable changed; compliance commit cannot replace media')
                manifest=worker._checkpoint(job,workspace,index_content=False)
                previous={r['name']:r for r in job['output_manifest'].get('artifacts',[])}
                previous.update({r['name']:r for r in manifest['artifacts']})
                manifest['artifacts']=list(previous.values())
                db.execute('UPDATE jobs SET output_manifest=?,updated=? WHERE id=?',(json.dumps(manifest),time.time(),job['id']))
                from production.tenancy import audit
                audit(db,job['tenant'],identity.subject,'compliance.evidence_committed',{'job':job['id'],'report_sha256':checksum(workspace/'production/compliance_report.json')})
            if job.get('workspace'):
                from content.service import ContentService
                ContentService(jobs,service).ingest_job(identity,job['id'])
            result={'job_id':job['id'],'status':json.loads((workspace/'production/compliance_report.json').read_text())['status'],'note':'Evidence committed; final approval and all other job/financial gates still apply.'}
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()

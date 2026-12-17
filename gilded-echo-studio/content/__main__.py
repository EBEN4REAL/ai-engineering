"""Local CMS CLI. No account connection or live publishing is activated."""
import argparse
import json
from pathlib import Path

from compliance.provenance import atomic_json
from content import calendar,packages
from content.platforms import PublishingService,analytics_unavailable
from content.service import ContentService
from production.__main__ import components
from production.contracts import Principal
from production.tenancy import TenantAccess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    commands={}
    for name in ('init','assemble','import-local','import-job','inventory','review','channel','channels','calendar','cancel-slot','export','publication-plan','history','record-upload','analytics'):
        p=sub.add_parser(name);commands[name]=p
        p.add_argument('--state',type=Path,default=Path('output/control'))
        p.add_argument('--tenant',default='local');p.add_argument('--subject',default='trusted-local-operator');p.add_argument('--workspace')
    for name in ('assemble','import-local'):
        commands[name].add_argument('--root',type=Path,required=True);commands[name].add_argument('--script',type=Path)
    commands['assemble'].add_argument('--no-derivatives',action='store_true')
    commands['import-job'].add_argument('--job',required=True)
    commands['inventory'].add_argument('--status',choices=('draft','approved','archived'))
    p=commands['review'];p.add_argument('--content',required=True);p.add_argument('--quality',type=float,required=True)
    p.add_argument('--evergreen',action='store_true');p.add_argument('--approve',action='store_true');p.add_argument('--watermark-reviewed',action='store_true')
    for name in ('hook','context','conclusion'):p.add_argument('--'+name,default='')
    p.add_argument('--reason',required=True)
    commands['channel'].add_argument('--profile',type=Path,required=True);commands['channel'].add_argument('--id')
    p=commands['calendar'];p.add_argument('--channel',required=True);p.add_argument('--date',required=True);p.add_argument('--period',choices=('week','month'),default='week')
    p.add_argument('--commit',action='store_true');p.add_argument('--include-drafts',action='store_true');p.add_argument('--out',type=Path)
    commands['cancel-slot'].add_argument('--slot',required=True);commands['cancel-slot'].add_argument('--reason',required=True)
    commands['export'].add_argument('--content',required=True);commands['export'].add_argument('--out',type=Path,required=True)
    p=commands['publication-plan'];p.add_argument('--content',required=True);p.add_argument('--channel',required=True);p.add_argument('--reason',required=True)
    p=commands['record-upload'];p.add_argument('--publication',required=True);p.add_argument('--remote-id',required=True);p.add_argument('--url',required=True);p.add_argument('--evidence',required=True)
    commands['analytics'].add_argument('--platform',choices=('youtube','facebook','instagram','tiktok'),required=True)
    args=parser.parse_args()
    if args.command=='assemble':
        script=json.loads((args.script or args.root/'script.json').read_text())
        result=packages.write(script,args.root,derivatives=not args.no_derivatives)
        from compliance.reports import build_safe
        compliance=build_safe(script,args.root)
        print(json.dumps({'manifest':str(args.root/'publishing_manifest.json'),'items':len(result['items']),
            'compliance_status':compliance['status'],'published':False},indent=2));return
    jobs,artifacts,control=components(args.state);content=ContentService(jobs,control)
    principal=Principal(args.tenant,args.subject,frozenset({'admin','platform:admin'}))
    workspace=args.workspace
    if not workspace:
        with jobs.connection() as db:workspaces=db.execute('SELECT id FROM workspaces WHERE tenant=?',(args.tenant,)).fetchall()
        if len(workspaces)==1:workspace=workspaces[0]['id']
        elif not workspaces and args.command=='init':workspace=TenantAccess(jobs).provision(principal,args.tenant,'Local content workspace',args.subject)
        else:parser.error('select an explicit --workspace from this tenant')
    if args.command=='init':
        example=json.loads((Path(__file__).resolve().parents[1]/'config/channel_profiles.v1.json').read_text())
        result={'workspace':workspace,'channels':[content.channel(principal,workspace,p) for p in example['profiles']],'notes':example['notes']}
    elif args.command=='import-local':result=content.ingest_local(principal,workspace,json.loads((args.script or args.root/'script.json').read_text()),args.root)
    elif args.command=='import-job':result=content.ingest_job(principal,args.job)
    elif args.command=='inventory':result=content.inventory(principal,workspace,args.status)
    elif args.command=='review':result=content.review(principal,args.content,quality=args.quality,evergreen=args.evergreen,hook=args.hook,context=args.context,conclusion=args.conclusion,watermark_free=args.watermark_reviewed,reason=args.reason,approved=args.approve)
    elif args.command=='channel':result=content.channel(principal,workspace,json.loads(args.profile.read_text()),args.id)
    elif args.command=='channels':result=content.channels(principal,workspace)
    elif args.command=='calendar':
        result=content.plan(principal,args.channel,args.date,args.period,commit=args.commit,include_drafts=args.include_drafts)
        if args.out:
            args.out.mkdir(parents=True,exist_ok=True);atomic_json(args.out/'calendar.json',result)
            (args.out/'calendar.md').write_text(calendar.render(result['rows'],result['timezone']))
            (args.out/'calendar.ics').write_text(calendar.ical(result['rows']))
    elif args.command=='cancel-slot':content.cancel_slot(principal,args.slot,args.reason);result={'slot':args.slot,'status':'cancelled'}
    elif args.command=='export':result=content.export(principal,args.content,args.out)
    elif args.command=='publication-plan':result=PublishingService(content).approve(principal,args.content,args.channel,args.reason)
    elif args.command=='record-upload':result=PublishingService(content).record_manual(principal,args.publication,remote_id=args.remote_id,url=args.url,evidence=args.evidence)
    elif args.command=='history':result=PublishingService(content).history(principal,workspace)
    else:content.access.require(principal,workspace,'production:read');result=analytics_unavailable(args.platform)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()

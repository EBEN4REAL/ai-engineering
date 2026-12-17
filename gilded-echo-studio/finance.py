"""Cost reporting and operator financial controls. See docs/COST_ENGINEERING.md.

This is a trusted, OS-owner CLI, not a customer-facing authorization API.
"""
import argparse
import json
from pathlib import Path

from costs.ledger import Ledger
from costs.pricing import Registry
from costs.reports import monthly, profitability, write_report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path)
    parser.add_argument('--policy',type=Path)
    parser.add_argument('--registry',type=Path)
    commands=parser.add_subparsers(dest='command',required=True)
    report=commands.add_parser('report')
    select=report.add_mutually_exclusive_group(required=True)
    select.add_argument('--production')
    select.add_argument('--root',type=Path)
    summary=commands.add_parser('monthly')
    summary.add_argument('--month',required=True)
    summary.add_argument('--tenant',default='local')
    summary.add_argument('--output',type=Path)
    project=commands.add_parser('project')
    project.add_argument('--subscription',default='9.99')
    project.add_argument('--packages',type=int,default=1)
    project.add_argument('--package-cost',required=True)
    project.add_argument('--fixed-monthly',required=True)
    project.add_argument('--subscribers',type=int,required=True)
    project.add_argument('--fees-per-subscription',required=True)
    commands.add_parser('validate-pricing')
    for name in ('topup','resume','kill','suspend','recover-job','authorize-premium'):
        cmd=commands.add_parser(name)
        cmd.add_argument('--actor',required=True)
        cmd.add_argument('--reason',required=True)
        if name not in ('suspend','recover-job'):
            cmd.add_argument('--production',required=True)
        if name=='topup':
            cmd.add_argument('--amount',required=True)
        if name in ('kill','suspend','authorize-premium'):
            cmd.add_argument('--off',action='store_true')
        if name=='recover-job':
            cmd.add_argument('--job',required=True)
    reconcile=commands.add_parser('reconcile')
    reconcile.add_argument('--reservation',required=True)
    reconcile.add_argument('--units',required=True,help='JSON object of provider-reported or measured usage')
    reconcile.add_argument('--actual-usd')
    reconcile.add_argument('--actual-cost-source',choices=('provider_response','provider_invoice'))
    reconcile.add_argument('--provider-reference')
    reconcile.add_argument('--failed',action='store_true')
    reconcile.add_argument('--confirmed-no-charge',action='store_true')
    reconcile.add_argument('--actor',required=True)
    reconcile.add_argument('--reason',required=True)
    args=parser.parse_args(argv)
    if args.command=='project':
        result=profitability(args.subscription,args.packages,args.package_cost,args.fixed_monthly,
                             args.subscribers,args.fees_per_subscription)
    elif args.command=='validate-pricing':
        result=Registry(args.registry).snapshot()
    else:
        book=Ledger(args.db,args.policy,args.registry)
        if args.command=='report':
            production=args.production
            if args.root:
                with book.connect() as db:
                    row=db.execute('SELECT id FROM productions WHERE root=?',(str(args.root.resolve()),)).fetchone()
                    if row is None:
                        parser.error('production folder has no metered runs; legacy history is not verified ledger data')
                    production=row['id']
            result=write_report(book,production)
        elif args.command=='monthly':
            result=monthly(book,args.month,args.tenant)
            if args.output:
                args.output.write_text(json.dumps(result,indent=2)+'\n')
        elif args.command=='recover-job':
            book.recover_job(args.job,actor=args.actor,reason=args.reason)
            result={'job':args.job,'status':'recovered; exposure retained until reconciliation'}
        elif args.command=='reconcile':
            import os
            if book.path.stat().st_uid!=os.geteuid() or not args.actor or not args.reason:
                raise PermissionError('reconciliation requires the finance database owner, actor and reason')
            if args.actual_usd is not None and not (args.actual_cost_source and args.provider_reference):
                parser.error('actual charges require a provider cost source and reference')
            book.settle(args.reservation,json.loads(args.units),actual_usd=args.actual_usd,
                        failed=args.failed,confirmed_no_charge=args.confirmed_no_charge,
                        metadata={'actual_cost_source':args.actual_cost_source,'provider_reference':args.provider_reference,
                                  'reconciled_by':args.actor,'reason':args.reason,
                                  'no_charge_evidence':args.reason if args.confirmed_no_charge else None})
            with book.transaction() as db:
                db.execute('INSERT INTO audit(created,actor,action,details) VALUES(?,?,?,?)',
                           (book.clock(),args.actor,'reconcile',json.dumps({'reservation':args.reservation,'reason':args.reason})))
            result={'reservation':args.reservation,'status':'reconciled'}
        else:
            book.admin(args.command,actor=args.actor,reason=args.reason,
                       production=getattr(args,'production',None),amount=getattr(args,'amount',None),
                       value=not getattr(args,'off',False))
            result={'action':args.command,'status':'applied'}
    print(json.dumps(result,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

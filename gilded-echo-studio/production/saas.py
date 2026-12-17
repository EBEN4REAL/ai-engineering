"""Local foundation demo and usage inspection; never starts billing or workers."""
import argparse
import json
from pathlib import Path
import time

from production.__main__ import components
from production.contracts import Principal
from production.credits import PlanRegistry


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('init-demo','usage'))
    parser.add_argument('--state',type=Path,default=Path('output/saas-local'))
    parser.add_argument('--tenant',default='demo')
    args=parser.parse_args()
    jobs,artifacts,service=components(args.state)
    operator=Principal(args.tenant,'trusted-local-operator',frozenset({'admin','platform:admin'}))
    credits=service.subscription.ledger
    if args.command=='init-demo':
        workspace=service.access.provision(operator,args.tenant,'Local demonstration','demo-owner')
        plan=PlanRegistry(Path(__file__).resolve().parents[1]/'config/subscription_plans.example.json').get('local_demo')
        start=int(time.time())
        end=start+86400  # short local fixture period; not a commercial billing interval
        credits.assign(operator,args.tenant,plan,interval='monthly',start=start,end=end,reason='Explicit one-day synthetic local fixture')
        credits.cycle(operator,args.tenant,start=start,end=end,reference='local-fixture',reason='Synthetic noncash allowance')
        result={'tenant':args.tenant,'workspace_id':workspace,'subject':'demo-owner','note':'Synthetic local records only. No checkout, payment or production was started.'}
    else:
        result=credits.summary(operator)
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()

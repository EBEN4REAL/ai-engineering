"""Measured production quantities plus explicitly labelled, incomplete cost estimates."""
import json
from pathlib import Path
from decimal import Decimal

from costs.pricing import Registry, decimal, dollars
from costs.ledger import Ledger


def production_report(book, production, *, probe_outputs=True):
    with book.connect() as db:
        prod = db.execute('SELECT * FROM productions WHERE id=?',(production,)).fetchone()
        if prod is None:
            raise ValueError('unknown production')
        rows = [dict(r) for r in db.execute('SELECT * FROM reservations WHERE production=? ORDER BY created,id',(production,))]
        jobs = [dict(r) for r in db.execute('SELECT * FROM jobs WHERE production=?',(production,))]
        alerts = [dict(r) for r in db.execute('SELECT * FROM alerts WHERE production=?',(production,))]
    actual, estimated, failed_actual, failed_estimate, pending = 0,0,0,0,0
    groups = {'stage':{},'provider':{}}
    usage, local_usage, kinds, cache, unpriced, assumptions = {},{},{},[],[],{}
    projected_cloud, missing_cloud = 0,False
    for row in rows:
        units = json.loads(row['used_units'] or row['units'])
        metadata = json.loads(row['metadata'])
        pricing = json.loads(row['pricing'])
        assumptions[pricing['sha256']] = pricing
        a = row['actual'] or 0
        e = row['estimate'] if row['actual'] is None else 0
        if e is None and row['billing'] != 'local' and row['status'] not in ('pending','uncertain'):
            unpriced.append({'operation':row['id'],'provider':row['provider'],'kind':row['kind']})
        e = e or 0
        actual += a
        estimated += e
        if row['status'] in ('failed','uncertain') or metadata.get('http_failed'):
            failed_actual += a
            failed_estimate += e
        if row['status'] in ('pending','uncertain'):
            pending += max(row['reserved'],a,e)
        for dimension,key in (('stage',row['stage']),('provider',row['provider'])):
            target = groups[dimension].setdefault(key,dict(actual_provider_usd=0,estimated_usd=0,operations=0))
            target['actual_provider_usd'] += a
            target['estimated_usd'] += e
            target['operations'] += 1
        item=kinds.setdefault(row['kind'],dict(events=0,usage={},billing_modes=[]))
        item['events']+=1
        if row['billing'] not in item['billing_modes']:
            item['billing_modes'].append(row['billing'])
        for metric,value in units.items():
            item['usage'][metric]=str(decimal(item['usage'].get(metric,0))+decimal(value))
            if row['billing']=='local':
                local_usage[metric]=max(local_usage.get(metric,Decimal(0)),decimal(value)) if metric=='peak_rss_mb' else local_usage.get(metric,Decimal(0))+decimal(value)
            usage[metric] = max(usage.get(metric,Decimal(0)),decimal(value)) if metric=='peak_rss_mb' else usage.get(metric,Decimal(0)) + decimal(value)
        if row['kind']=='cache_hit':
            avoided = metadata.get('avoided_units',{})
            registry = object.__new__(Registry)
            registry.data = pricing
            saved = registry.quote(row['provider'],metadata.get('avoided_kind'),avoided)
            cache.append(dict(provider=row['provider'],avoided_kind=metadata.get('avoided_kind'),avoided_usage=avoided,
                              estimated_avoided_usd=dollars(saved) if saved is not None else None))
        if row['kind']=='stage' and row['billing']=='local':
            registry = object.__new__(Registry)
            registry.data=pricing
            cost = registry.cloud_quote(units.get('wall_seconds',0))
            if cost is None:
                missing_cloud=True
            else:
                projected_cloud += cost
    for dimension in groups.values():
        for target in dimension.values():
            for field in ('actual_provider_usd','estimated_usd'):
                target[field]=dollars(target[field])
    root=Path(prod['root'])
    logical,physical,seen=0,0,set()
    for path in root.rglob('*'):
        if path.is_file() and not path.name.startswith('cost_report') and '.gilded_echo' not in path.parts:
            stat=path.stat()
            logical+=stat.st_size
            key=(stat.st_dev,stat.st_ino)
            if key not in seen:
                physical+=stat.st_size
                seen.add(key)
    long_seconds,short_seconds=0.0,0.0
    output_measurements=[]
    if probe_outputs:
        import qa
        candidates=list(root.glob('*.mp4'))+list((root/'shorts').glob('*.mp4'))
        for path in candidates:
            if '.part' in path.name:
                continue
            try:
                data=qa.probe(path)
            except Exception as exc:
                output_measurements.append(dict(path=str(path.relative_to(root)),error=type(exc).__name__))
                continue
            seconds=data['video_duration']
            if path.parent==root:
                long_seconds+=seconds
            else:
                short_seconds+=seconds
            output_measurements.append(dict(path=str(path.relative_to(root)),seconds=seconds))
    minutes=Decimal(str((long_seconds+short_seconds)/60))
    measured_local=any(r['billing']=='local' and r['kind']=='stage' for r in rows)
    open_rows=[row for row in rows if row['status'] in ('pending','uncertain')]
    complete=bool(book.registry.data.get('all_variable_cost_categories_covered',False)) and bool(rows) and not unpriced and not open_rows and not missing_cloud and book.registry.data.get('commercial_licensing_verified',False)
    failed_jobs={job['id'] for job in jobs if job['status'] in ('failed','blocked','interrupted')}
    failed_attempt_cost=sum((row['actual'] if row['actual'] is not None else row['estimate'] or 0) for row in rows if row['job'] in failed_jobs)
    fixed_actual=sum(row['actual'] or 0 for row in rows if row['kind']=='fixed_infrastructure')
    fixed_estimated=sum(row['estimate'] or 0 for row in rows if row['kind']=='fixed_infrastructure' and row['actual'] is None)
    cloud_estimated=sum(row['estimate'] or 0 for row in rows if row['kind']=='stage' and row['billing']=='external' and row['actual'] is None)
    cloud_actual=sum(row['actual'] or 0 for row in rows if row['kind']=='stage' and row['billing']=='external')
    selected=actual+estimated
    variable=selected-fixed_actual-fixed_estimated
    plan_cost=variable+projected_cloud if not missing_cloud else None
    try:
        checkpoint=json.loads((root/'.gilded_echo/finance_checkpoint.json').read_text())
    except (OSError,ValueError):
        checkpoint=None
    report=dict(schema_version=1,last_financial_stop=checkpoint,financial_state=prod['state'],production_id=production,tenant_id=prod['tenant'],status=prod['state'],stop_reason=prod['reason'],
        currency='USD',ledger_measurement_window={'first_event':rows[0]['created'] if rows else None,'latest_event':rows[-1]['created'] if rows else None,'historical_usage_not_backfilled':True},
        variable_cost_subtotal_usd=dollars(variable),fixed_infrastructure_costs=dict(actual_usd=dollars(fixed_actual),estimated_usd=dollars(fixed_estimated)),
        production_duration_seconds=None if any(row['kind']=='stage' and not row['used_units'] for row in open_rows) else sum(float(json.loads(row['used_units'] or '{}').get('wall_seconds',0)) for row in rows if row['kind']=='stage'),
        long_form_output_seconds=long_seconds,shorts_output_seconds=short_seconds,total_generated_video_minutes=float(minutes),
        output_measurements=output_measurements,cost_by_stage=groups['stage'],cost_by_provider=groups['provider'],
        actual_provider_reported_usd=dollars(actual),estimated_operations_usd=dollars(estimated),
        total_actual_plus_estimated_usd=dollars(selected),known_cost_subtotal_usd=dollars(selected),
        total_production_cost_usd=dollars(plan_cost) if complete and plan_cost is not None else None,
        cost_of_failed_attempts_usd=dollars(failed_attempt_cost),
        failed_production_attempts=[job for job in jobs if job['id'] in failed_jobs],
        total_cost_is_verified=False,coverage_complete=complete,
        outstanding_operations=[dict(id=row['id'],status=row['status'],reserved_units=json.loads(row['units']),reserved_usd=dollars(row['reserved'])) for row in open_rows],
        worst_case_committed_exposure_usd=dollars(sum(book._exposure(row) for row in rows)),
        outstanding_reserved_usd=dollars(pending),cost_of_failed_operations=dict(actual_provider_usd=dollars(failed_actual),estimated_usd=dollars(failed_estimate)),
        cost_per_completed_video_minute_usd=str(Decimal(plan_cost)/Decimal(1000000)/minutes) if minutes and complete and plan_cost is not None else None,
        known_cost_subtotal_per_minute_usd=str(Decimal(selected)/Decimal(1000000)/minutes) if minutes else None,
        cost_per_documentary_package_usd=dollars(plan_cost) if plan_cost is not None and complete and abs(long_seconds-900)<1 and abs(short_seconds-300)<1 and sum('/' in item.get('path','') for item in output_measurements)==5 else None,
        package_cost_note='Observed production is not assumed to equal the standard package. Planning cost is incomplete until worker, licensing and provider rates are configured.',
        standard_package_target=dict(documentary_minutes=15,shorts_minutes=5,target_direct_cost_usd='1',verified=False),
        estimated_cloud_execution_usd=None if missing_cloud else dollars(projected_cloud+cloud_estimated),
        actual_cloud_execution_usd=dollars(cloud_actual),
        planning_variable_cost_usd=dollars(plan_cost) if plan_cost is not None else None,
        usage_totals={k:str(v) for k,v in usage.items()},usage_by_operation_kind=kinds,
        local_execution_resource_consumption={k:str(v) for k,v in local_usage.items()},
        gpu_processing_duration_seconds=float(usage['gpu_seconds']) if 'gpu_seconds' in usage else None,
        memory_allocation_note='Sampled peak process-tree RSS is measured; allocator byte totals and GB-seconds are not inferred.', gpu_note='GPU wall time cannot be inferred from system Metal utilization; adapters must supply measured accelerator seconds.',
        storage=dict(logical_bytes=logical,unique_inode_bytes=physical,retention_cost_usd=None,
                     note='Snapshot bytes are measured; retention and egress require GB-month and bytes-transferred events. Source media download bodies are metered; a serving layer is not implemented.'),
        cache_savings=cache,commercial_licensing=dict(verified=book.registry.data.get('commercial_licensing_verified',False),
            actual_usd=dollars(sum(r['actual'] or 0 for r in rows if r['kind']=='media_licensing')),
            estimated_usd=dollars(sum((r['estimate'] or 0) for r in rows if r['kind']=='media_licensing' and r['actual'] is None))),
        pricing_assumptions=list(assumptions.values()) or [book.registry.snapshot()],unpriced_operations=unpriced,
        fixed_infrastructure_monthly=book.registry.data['fixed_monthly'],jobs=jobs,alerts=alerts,
        limits=dict(production_budget_usd=dollars(prod['budget']),policy=book.policy),
        exclusions=['Subscription taxes, payment fees, refunds and support are not assumed zero.',
                    'Local CPU usage is not a provider bill. Cloud projections are not actual charges.',
                    'No full-package commercial cost or contribution margin has been verified.'])
    return report


def write_report(book,production,probe_outputs=True):
    from inference import atomic_json
    report=production_report(book,production,probe_outputs=probe_outputs)
    with book.connect() as db:
        root=Path(db.execute('SELECT root FROM productions WHERE id=?',(production,)).fetchone()[0])
    atomic_json(root/'cost_report.json',report)
    lines=[f"# Cost report: {production}",'',f"Provider-reported actual charges: ${report['actual_provider_reported_usd']}.",
           f"Estimated operation costs: ${report['estimated_operations_usd']}.",
           f"Projected cloud execution: {report['estimated_cloud_execution_usd'] or 'unpriced'} USD.",
           f"Outstanding reserved exposure: ${report['outstanding_reserved_usd']}.",
           f"Cost coverage complete: {report['coverage_complete']}. This report does not establish the $1 package target.",'',
           '## Stages','', '| Stage | Actual USD | Estimated USD | Operations |','|---|---:|---:|---:|']
    for stage,row in report['cost_by_stage'].items():
        lines.append(f"| {stage} | {row['actual_provider_usd']} | {row['estimated_usd']} | {row['operations']} |")
    lines+=['','## Limits and assumptions','']+['- '+v for v in report['exclusions']]
    (root/'cost_report.md').write_text('\n'.join(lines)+'\n')
    return report


def monthly(book,month,tenant='local'):
    import re
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month):
        raise ValueError('month must be YYYY-MM')
    with book.connect() as db:
        rows=db.execute('SELECT r.* FROM reservations r JOIN productions p ON p.id=r.production WHERE p.tenant=? AND substr(r.created,1,7)=?',(tenant,month)).fetchall()
        pending=db.execute("SELECT r.* FROM reservations r JOIN productions p ON p.id=r.production WHERE p.tenant=? AND r.status IN ('pending','uncertain')",(tenant,)).fetchall()
    actual=sum(r['actual'] or 0 for r in rows)
    estimated=sum(r['estimate'] or 0 for r in rows if r['actual'] is None)
    providers,usage,assumptions={},{},{}
    projected,missing_cloud=0,False
    for row in rows:
        provider=providers.setdefault(row['provider'],{'actual_provider_usd':0,'estimated_usd':0,'operations':0})
        provider['actual_provider_usd']+=row['actual'] or 0
        provider['estimated_usd']+=(row['estimate'] or 0) if row['actual'] is None else 0
        provider['operations']+=1
        for key,value in json.loads(row['used_units'] or '{}').items():
            usage[key]=max(usage.get(key,Decimal(0)),decimal(value)) if key=='peak_rss_mb' else usage.get(key,Decimal(0))+decimal(value)
        pricing=json.loads(row['pricing'])
        assumptions[pricing['sha256']]=pricing
        if row['kind']=='stage' and row['billing']=='local':
            registry=object.__new__(Registry)
            registry.data=pricing
            quote=registry.cloud_quote(json.loads(row['used_units'] or '{}').get('wall_seconds',0))
            if quote is None:
                missing_cloud=True
            else:
                projected+=quote
    for provider in providers.values():
        for field in ('actual_provider_usd','estimated_usd'):
            provider[field]=dollars(provider[field])
    return dict(month=month,tenant_id=tenant,currency='USD',accounting_basis='UTC request-admission month; not a general-ledger or cash-recognition statement',
        operations=len(rows),productions=len({r['production'] for r in rows}),
        actual_provider_usd=dollars(actual),estimated_usd=dollars(estimated),known_cost_subtotal_usd=dollars(actual+estimated),
        projected_local_execution_on_cloud_usd=None if missing_cloud else dollars(projected),
        outstanding_reserved_usd=dollars(sum(r['reserved'] for r in pending)),
        outstanding_operations_all_admission_months=len(pending),
        failed_operations=sum(r['status'] in ('failed','uncertain') or json.loads(r['metadata']).get('http_failed',False) for r in rows),
        unpriced_operations=sum(r['estimate'] is None and r['actual'] is None and r['billing']!='local' for r in rows),
        usage_totals={key:str(value) for key,value in usage.items()},cost_by_provider=providers,
        fixed_monthly=book.registry.data['fixed_monthly'],pricing_version=book.registry.data['version'],
        pricing_assumptions=list(assumptions.values()),total_cost_is_verified=False,
        note='Subtotals exclude unconfigured retention, delivery, licensing, fees and other missing costs; no margin is verified.')


def profitability(price,packages,package_cost,fixed_monthly,subscribers,fees=0):
    price,cost,fixed,fees=map(decimal,(price,package_cost,fixed_monthly,fees))
    if int(packages)<1 or int(subscribers)<1 or price<=0:
        raise ValueError('positive package allowance, subscriber count, and price required')
    per_sub=cost*int(packages)+fixed/int(subscribers)+fees
    return dict(basis='scenario estimate, not verified actual profitability',subscription_usd=str(price),
        allowance_packages=int(packages),standard_package='15-minute documentary plus five one-minute Shorts',
        package_cost_assumption_usd=str(cost),full_allowance_cost_per_subscriber_usd=str(per_sub),
        contribution_usd=str(price-per_sub),contribution_margin_percent=str((price-per_sub)/price*100),
        maximum_all_in_cost_for_70_percent_margin_usd=str(price*Decimal('0.30')),
        target_70_percent_met=per_sub<=price*Decimal('0.30'),fixed_monthly_assumption_usd=str(fixed),
        subscribers=int(subscribers),fees_per_subscription_assumption_usd=str(fees),
        exclusions='Taxes, refunds, support and unconfigured licensing must be added before claiming a sustainable margin.')

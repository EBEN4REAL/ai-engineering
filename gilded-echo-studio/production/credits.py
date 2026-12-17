"""Append-only customer allowance accounting, separate from provider USD costs.

All grants, reservations and job admission share the JobStore transaction. Integers
represent seconds/credits, never binary floating-point money or mutable balances.
No payment is taken and the default plan registry grants nothing.
"""
import json
import math
from pathlib import Path
import time
import uuid

from costs.pricing import decimal
from production.contracts import AuthorizationError, Conflict, NeedsApproval, identifier
from production.tenancy import TenantAccess, audit, platform


METRICS = {'production_seconds', 'premium_credits'}


def units(value, positive=False):
    if type(value) is not int or not (1 if positive else 0) <= value <= 1_000_000_000:
        raise ValueError('bounded nonnegative integer units required')
    return value


class PlanRegistry:
    def __init__(self, path=None):
        self.data = json.loads(Path(path or Path(__file__).resolve().parents[1]/'config/subscription_plans.v1.json').read_text())
        if self.data.get('schema_version') != 1 or not self.data.get('version') or not isinstance(self.data.get('plans'), dict):
            raise ValueError('versioned plan registry required')
        for name, plan in self.data['plans'].items():
            identifier(name)
            if set(plan.get('allowances', {})) != METRICS or not plan.get('intervals') or not set(plan['intervals']) <= {'monthly', 'annual'}:
                raise ValueError('plan requires explicit allowances and intervals')
            for value in plan['allowances'].values():
                units(value)
            units(plan['max_production_seconds'], True)
            units(plan['max_premium_credits_per_job'])
            if not 1 <= plan['max_stages'] <= 20 or not 1 <= plan['max_concurrent_jobs'] <= 100 or decimal(plan['budget_usd']) <= 0:
                raise ValueError('invalid plan protection limits')

    def get(self, name):
        try:
            return dict(self.data['plans'][name], registry_version=self.data['version'], plan_id=name)
        except KeyError:
            raise ValueError('no configured subscription plan') from None


class CreditLedger:
    def __init__(self, jobs, clock=time.time):
        self.jobs, self.clock = jobs, clock
        TenantAccess(jobs)
        with jobs.connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS saas_subscriptions(tenant TEXT PRIMARY KEY,plan TEXT NOT NULL,status TEXT NOT NULL,interval TEXT NOT NULL,period_start REAL NOT NULL,period_end REAL NOT NULL,revision INTEGER NOT NULL,cancel_at_end INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS allowance_cycles(tenant TEXT NOT NULL,start REAL NOT NULL,end REAL NOT NULL,reference TEXT NOT NULL,PRIMARY KEY(tenant,start));
            CREATE TABLE IF NOT EXISTS credit_lots(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,metric TEXT NOT NULL,expires REAL NOT NULL,reference TEXT NOT NULL,UNIQUE(tenant,reference,metric));
            CREATE TABLE IF NOT EXISTS credit_entries(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,lot TEXT NOT NULL,amount INTEGER NOT NULL,kind TEXT NOT NULL,job TEXT,reference TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,created REAL NOT NULL,UNIQUE(tenant,reference));
            CREATE INDEX IF NOT EXISTS credit_balance ON credit_entries(tenant,lot);
            CREATE TABLE IF NOT EXISTS credit_holds(job TEXT NOT NULL,tenant TEXT NOT NULL,metric TEXT NOT NULL,lot TEXT NOT NULL,reserved INTEGER NOT NULL,consumed INTEGER NOT NULL DEFAULT 0,state TEXT NOT NULL DEFAULT 'active',PRIMARY KEY(job,metric,lot));
            CREATE TABLE IF NOT EXISTS output_usage(job TEXT NOT NULL,tenant TEXT NOT NULL,name TEXT NOT NULL,sha TEXT NOT NULL,seconds INTEGER NOT NULL,created REAL NOT NULL,completed INTEGER NOT NULL DEFAULT 0,authorized INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(job,name,sha));
            CREATE TABLE IF NOT EXISTS credit_restorations(original TEXT NOT NULL,entry TEXT NOT NULL,amount INTEGER NOT NULL);
            CREATE TRIGGER IF NOT EXISTS credits_no_update BEFORE UPDATE ON credit_entries BEGIN SELECT RAISE(ABORT,'append-only credits'); END;
            CREATE TRIGGER IF NOT EXISTS credits_no_delete BEFORE DELETE ON credit_entries BEGIN SELECT RAISE(ABORT,'append-only credits'); END;
            CREATE TRIGGER IF NOT EXISTS lots_no_update BEFORE UPDATE ON credit_lots BEGIN SELECT RAISE(ABORT,'immutable credit lots'); END;
            CREATE TRIGGER IF NOT EXISTS lots_no_delete BEFORE DELETE ON credit_lots BEGIN SELECT RAISE(ABORT,'immutable credit lots'); END;
            ''')

    def _entry(self, db, tenant, lot, amount, kind, reference, actor, reason, job=None):
        prior = db.execute('SELECT * FROM credit_entries WHERE tenant=? AND reference=?', (tenant, reference)).fetchone()
        values = (lot, amount, kind, job, actor, reason)
        if prior:
            if tuple(prior[k] for k in ('lot','amount','kind','job','actor','reason')) != values:
                raise Conflict('credit idempotency reference changed')
            return prior['id']
        entry = uuid.uuid4().hex
        db.execute('INSERT INTO credit_entries VALUES(?,?,?,?,?,?,?,?,?,?)', (entry, tenant, lot, amount, kind, job, reference, actor, reason, self.clock()))
        return entry

    def assign(self, principal, tenant, plan, *, interval, start, end, status='active', revision=1, cancel_at_end=False, reason):
        platform(principal); identifier(tenant)
        if status not in ('active','past_due','unpaid','expired','cancelled','incomplete') or interval not in plan['intervals'] or not all(math.isfinite(v) for v in (start,end)) or not start < end or not reason or type(revision) is not int or revision < 1:
            raise ValueError('valid subscription period, state, revision and reason required')
        encoded = json.dumps(plan, sort_keys=True)
        with self.jobs.transaction() as db:
            prior = db.execute('SELECT * FROM saas_subscriptions WHERE tenant=?', (tenant,)).fetchone()
            if prior and revision <= prior['revision']:
                if revision == prior['revision'] and (encoded,status,interval,start,end,int(cancel_at_end)) == tuple(prior[k] for k in ('plan','status','interval','period_start','period_end','cancel_at_end')):
                    return
                raise Conflict('subscription update is stale or changed')
            db.execute('INSERT OR REPLACE INTO saas_subscriptions VALUES(?,?,?,?,?,?,?,?)', (tenant,encoded,status,interval,start,end,revision,int(cancel_at_end)))
            existing = db.execute('SELECT max_upload_bytes FROM tenant_limits WHERE tenant=?', (tenant,)).fetchone()
            db.execute('INSERT OR REPLACE INTO tenant_limits VALUES(?,?,?)', (tenant,plan['max_concurrent_jobs'],existing[0] if existing else 30_000_000))
            audit(db,tenant,principal.subject,'subscription.assigned',{'plan_id':plan['plan_id'],'revision':revision,'status':status,'reason':reason})

    def active(self, db, tenant):
        row = db.execute('SELECT * FROM saas_subscriptions WHERE tenant=?', (tenant,)).fetchone()
        if not row or row['status'] != 'active' or not row['period_start'] <= self.clock() < row['period_end']:
            raise AuthorizationError('subscription is not active in the funded period')
        return row, json.loads(row['plan'])

    def _grant(self, db, tenant, metric, amount, expires, reference, actor, reason):
        if metric not in METRICS or not math.isfinite(expires) or expires <= self.clock() or not reference or len(reference)>200 or not reason:
            raise ValueError('valid metric, future expiry, reference and reason required')
        units(amount, True)
        prior = db.execute('SELECT * FROM credit_lots WHERE tenant=? AND reference=? AND metric=?', (tenant,reference,metric)).fetchone()
        lot = prior['id'] if prior else uuid.uuid4().hex
        if prior and prior['expires'] != expires:
            raise Conflict('grant expiry changed for the same reference')
        if not prior:
            db.execute('INSERT INTO credit_lots VALUES(?,?,?,?,?)', (lot,tenant,metric,expires,reference))
        return self._entry(db,tenant,lot,amount,'grant',reference+':'+metric,actor,reason)

    def grant(self, principal, tenant, metric, amount, *, expires, reference, reason):
        platform(principal); identifier(tenant)
        with self.jobs.transaction() as db:
            entry = self._grant(db,tenant,metric,amount,expires,reference,principal.subject,reason)
            audit(db,tenant,principal.subject,'credits.granted',{'entry':entry,'metric':metric,'amount':amount,'reference':reference,'reason':reason})
            return entry

    def cycle(self, principal, tenant, *, start, end, reference, reason):
        platform(principal)
        with self.jobs.transaction() as db:
            sub, plan = self.active(db,tenant)
            if not all(math.isfinite(v) for v in (start,end)) or not sub['period_start'] <= start <= self.clock() < end <= sub['period_end'] or not reason:
                raise ValueError('allowance cycle must lie within the current funded subscription')
            prior = db.execute('SELECT * FROM allowance_cycles WHERE tenant=? AND start=?', (tenant,start)).fetchone()
            if prior:
                if prior['end'] != end or prior['reference'] != reference:
                    raise Conflict('allowance cycle reference changed')
                return
            if db.execute('SELECT 1 FROM allowance_cycles WHERE tenant=? AND start<? AND end>?', (tenant,end,start)).fetchone():
                raise Conflict('allowance cycles cannot overlap, including after an upgrade')
            db.execute('INSERT INTO allowance_cycles VALUES(?,?,?,?)', (tenant,start,end,reference))
            for metric, amount in plan['allowances'].items():
                if amount:
                    self._grant(db,tenant,metric,amount,end,'cycle:'+reference,principal.subject,reason)
            audit(db,tenant,principal.subject,'allowance.funded',{'start':start,'end':end,'reference':reference,'reason':reason})

    def _reserve(self, db, tenant, job, metric, amount):
        units(amount)
        remaining = amount
        lots = db.execute('''SELECT l.id,l.expires,coalesce((SELECT sum(amount) FROM credit_entries e WHERE e.lot=l.id),0)-
            coalesce((SELECT sum(reserved-consumed) FROM credit_holds h WHERE h.lot=l.id AND h.state='active'),0) AS available
            FROM credit_lots l WHERE tenant=? AND metric=? AND expires>? ORDER BY expires,id''', (tenant,metric,self.clock())).fetchall()
        for lot in lots:
            take = min(remaining,max(0,lot['available']))
            if take:
                prior=db.execute('SELECT state FROM credit_holds WHERE job=? AND metric=? AND lot=?',(job,metric,lot['id'])).fetchone()
                if prior and prior['state']!='active':
                    raise Conflict('closed reservations require a new production request')
                db.execute('''INSERT INTO credit_holds(job,tenant,metric,lot,reserved) VALUES(?,?,?,?,?)
                    ON CONFLICT(job,metric,lot) DO UPDATE SET reserved=reserved+excluded.reserved''', (job,tenant,metric,lot['id'],take))
                remaining -= take
        if remaining:
            raise AuthorizationError('insufficient unexpired allowance including in-flight reservations')

    def consume(self, db, tenant, job, metric, amount, reference):
        units(amount)
        holds = db.execute("SELECT h.* FROM credit_holds h JOIN credit_lots l ON l.id=h.lot WHERE h.tenant=? AND h.job=? AND h.metric=? AND h.state='active' AND l.expires>? ORDER BY l.expires,h.lot", (tenant,job,metric,self.clock())).fetchall()
        if sum(h['reserved']-h['consumed'] for h in holds)<amount:
            raise NeedsApproval('Reserved allowance exhausted; preserve work and authorize additional credits')
        remaining = amount
        for hold in holds:
            take = min(remaining,hold['reserved']-hold['consumed'])
            if take:
                self._entry(db,tenant,hold['lot'],-take,'usage',reference+':'+hold['lot'],'worker','Verified generated output or premium operation',job)
                db.execute('UPDATE credit_holds SET consumed=consumed+? WHERE job=? AND metric=? AND lot=?', (take,job,metric,hold['lot']))
                remaining -= take

    def check_job(self, tenant, job):
        with self.jobs.connection() as db:
            if not db.execute('SELECT 1 FROM credit_holds WHERE job=? AND tenant=?',(job,tenant)).fetchone():
                if db.execute('SELECT 1 FROM saas_subscriptions WHERE tenant=?',(tenant,)).fetchone():
                    raise NeedsApproval('This production has no funded subscription reservation')
                return False  # legacy trusted operator production
            try:
                self.active(db,tenant)
            except AuthorizationError:
                raise NeedsApproval('Subscription expired or suspended; completed work is preserved') from None
            if db.execute("SELECT 1 FROM credit_holds h JOIN credit_lots l ON l.id=h.lot WHERE h.job=? AND h.tenant=? AND h.state='active' AND l.expires<=?",(job,tenant,self.clock())).fetchone():
                raise NeedsApproval('An allowance reservation expired; preserve completed work and reconcile before resuming')
            if not db.execute("SELECT 1 FROM credit_holds h JOIN credit_lots l ON l.id=h.lot WHERE h.job=? AND h.tenant=? AND h.state='active' AND l.expires>?", (job,tenant,self.clock())).fetchone():
                raise NeedsApproval('Reserved allowances expired or were closed; preserve completed work')
        return True

    def premium(self, tenant, job, amount, reference):
        units(amount, True)
        with self.jobs.transaction() as db:
            self.active(db,tenant)
            marker='premium:'+job+':'+reference
            prior=db.execute("SELECT coalesce(sum(-amount),0) FROM credit_entries WHERE tenant=? AND job=? AND kind='usage' AND reference LIKE ? ESCAPE '\\'", (tenant,job,marker.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+':%')).fetchone()[0]
            if prior:
                if prior!=amount:
                    raise Conflict('premium credit operation changed')
                return
            self.consume(db,tenant,job,'premium_credits',amount,marker)
            audit(db,tenant,'worker','premium.submitted',{'job':job,'units':amount,'reference':reference})

    def record_output(self, tenant, job, name, sha, seconds):
        units(seconds, True)
        with self.jobs.transaction() as db:
            prior=db.execute('SELECT * FROM output_usage WHERE tenant=? AND job=? AND name=? AND sha=?', (tenant,job,name,sha)).fetchone()
            if prior and prior['seconds']!=seconds:
                raise Conflict('output duration changed for identical content')
            if prior and prior['authorized']:
                return
            db.execute('INSERT OR IGNORE INTO output_usage(job,tenant,name,sha,seconds,created) VALUES(?,?,?,?,?,?)', (job,tenant,name,sha,seconds,self.clock()))
        # Keep the measured generation record even if the credit boundary stops work.
        with self.jobs.transaction() as db:
            if db.execute('SELECT authorized FROM output_usage WHERE tenant=? AND job=? AND name=? AND sha=?',(tenant,job,name,sha)).fetchone()[0]:
                return
            self.consume(db,tenant,job,'production_seconds',seconds,'output:'+job+':'+name+':'+sha)
            db.execute('UPDATE output_usage SET authorized=1 WHERE tenant=? AND job=? AND name=? AND sha=?',(tenant,job,name,sha))
            audit(db,tenant,'worker','output.generated',{'job':job,'name':name,'seconds':seconds,'sha':sha})

    def extend(self, principal, tenant, job, metric, amount, reason):
        platform(principal); units(amount,True)
        if metric not in METRICS or not reason:
            raise ValueError('metric and audit reason required')
        with self.jobs.transaction() as db:
            self.active(db,tenant)
            row=db.execute('SELECT state FROM jobs WHERE id=? AND tenant=?',(job,tenant)).fetchone()
            if not row or row['state'] not in ('failed','paused','cancelled','awaiting_approval'):
                raise Conflict('extend reservations only while a production is stopped')
            if db.execute("SELECT 1 FROM credit_holds WHERE job=? AND state='released'",(job,)).fetchone():
                raise Conflict('closed production reservations cannot reopen')
            db.execute("UPDATE credit_holds SET state='expired' WHERE job=? AND tenant=? AND state='active' AND lot IN (SELECT id FROM credit_lots WHERE expires<=?)",(job,tenant,self.clock()))
            self._reserve(db,tenant,job,metric,amount)
            audit(db,tenant,principal.subject,'credits.reservation_extended',{'job':job,'metric':metric,'amount':amount,'reason':reason})

    def complete(self, tenant, job):
        with self.jobs.transaction() as db:
            self.complete_in_db(db,tenant,job)

    def complete_in_db(self, db, tenant, job, actor='control'):
        row=db.execute("SELECT state FROM jobs WHERE id=? AND tenant=?", (job,tenant)).fetchone()
        if not row or row['state']!='completed':
            raise Conflict('output completion requires an approved completed job')
        if db.execute('SELECT 1 FROM output_usage WHERE job=? AND tenant=? AND authorized=0',(job,tenant)).fetchone():
            raise Conflict('unreconciled output allowance prevents completion')
        # Only the latest logical version is a completed customer output.
        db.execute('UPDATE output_usage SET completed=0 WHERE job=? AND tenant=?',(job,tenant))
        db.execute('''UPDATE output_usage SET completed=1 WHERE job=? AND tenant=? AND rowid IN
            (SELECT max(rowid) FROM output_usage WHERE job=? AND tenant=? GROUP BY name)''', (job,tenant,job,tenant))
        db.execute("UPDATE credit_holds SET state='released' WHERE job=? AND tenant=?", (job,tenant))
        audit(db,tenant,actor,'output.completed',{'job':job})

    def release(self, principal, tenant, job, reason):
        platform(principal)
        with self.jobs.transaction() as db:
            row=db.execute('SELECT state FROM jobs WHERE id=? AND tenant=?', (job,tenant)).fetchone()
            if not row or row['state'] not in ('failed','cancelled','completed') or not reason:
                raise Conflict('close only a stopped production with an audit reason')
            db.execute("UPDATE credit_holds SET state='released' WHERE job=? AND tenant=?", (job,tenant))
            audit(db,tenant,principal.subject,'credits.unused_released',{'job':job,'reason':reason})

    def restore(self, principal, tenant, original, amount, reference, reason):
        platform(principal); units(amount,True)
        with self.jobs.transaction() as db:
            source=db.execute('SELECT * FROM credit_entries WHERE id=? AND tenant=? AND amount<0', (original,tenant)).fetchone()
            if not source or not reason:
                raise AuthorizationError('restoration requires an original tenant debit and audit reason')
            prior=db.execute('SELECT id FROM credit_entries WHERE tenant=? AND reference=?', (tenant,reference)).fetchone()
            if prior:
                expected=db.execute('SELECT * FROM credit_restorations WHERE entry=? AND original=? AND amount=?', (prior['id'],original,amount)).fetchone()
                if not expected:
                    raise Conflict('restoration reference changed')
                return prior['id']
            restored=db.execute('SELECT coalesce(sum(amount),0) FROM credit_restorations WHERE original=?', (original,)).fetchone()[0]
            if restored+amount > -source['amount']:
                raise Conflict('restoration exceeds the original debit')
            entry=self._entry(db,tenant,source['lot'],amount,'restoration',reference,principal.subject,reason,source['job'])
            db.execute('INSERT INTO credit_restorations VALUES(?,?,?)', (original,entry,amount))
            audit(db,tenant,principal.subject,'credits.restored',{'original':original,'entry':entry,'amount':amount,'reason':reason})
            return entry

    def summary(self, principal):
        principal.require('production:read')
        with self.jobs.connection() as db:
            balance={}
            for metric in sorted(METRICS):
                total=db.execute('SELECT coalesce(sum(e.amount),0) FROM credit_entries e JOIN credit_lots l ON l.id=e.lot WHERE e.tenant=? AND l.metric=? AND l.expires>?', (principal.tenant_id,metric,self.clock())).fetchone()[0]
                held=db.execute("SELECT coalesce(sum(h.reserved-h.consumed),0) FROM credit_holds h JOIN credit_lots l ON l.id=h.lot WHERE h.tenant=? AND h.metric=? AND h.state='active' AND l.expires>?", (principal.tenant_id,metric,self.clock())).fetchone()[0]
                balance[metric]={'unexpired_balance':total,'reserved':held,'available':total-held}
            usage=db.execute('SELECT coalesce(sum(seconds),0),coalesce(sum(CASE WHEN completed=1 THEN seconds ELSE 0 END),0) FROM output_usage WHERE tenant=?', (principal.tenant_id,)).fetchone()
        return {'tenant':principal.tenant_id,'credits':balance,'generated_seconds':usage[0],'completed_seconds':usage[1],'generated_minutes':usage[0]/60,'completed_minutes':usage[1]/60}


class Entitlements:
    """Composed authorizer: explicit SaaS records; legacy local plans stay usable."""
    def __init__(self, jobs, legacy):
        self.jobs,self.legacy,self.ledger=jobs,legacy,CreditLedger(jobs)

    def authorize(self, principal, budget_usd, stages):
        principal.require('production:create')
        with self.jobs.connection() as db:
            has=db.execute('SELECT 1 FROM saas_subscriptions WHERE tenant=?', (principal.tenant_id,)).fetchone()
            if has:
                _,plan=self.ledger.active(db,principal.tenant_id)
                if not 0<decimal(budget_usd)<=decimal(plan['budget_usd']) or not 1<=len(stages)<=plan['max_stages']:
                    raise AuthorizationError('request exceeds configured entitlement')
                return
        self.legacy.authorize(principal,budget_usd,stages)
        if 'platform:admin' not in principal.scopes:
            raise AuthorizationError('customer production requires a funded configurable SaaS plan')

    def admit(self, db, tenant, config, job_id=None):
        if not db.execute('SELECT 1 FROM saas_subscriptions WHERE tenant=?', (tenant,)).fetchone():
            return self.legacy.admit(db,tenant,config,job_id=job_id)
        _,plan=self.ledger.active(db,tenant)
        seconds=config.get('reserved_output_seconds') or plan['max_production_seconds']
        premium=config.get('premium_credits',0)
        if not job_id or not 0<decimal(config['budget_usd'])<=decimal(plan['budget_usd']) or len(config['stages'])>plan['max_stages'] or seconds>plan['max_production_seconds'] or premium>plan['max_premium_credits_per_job']:
            raise AuthorizationError('request exceeds entitlement at admission')
        self.ledger._reserve(db,tenant,job_id,'production_seconds',seconds)
        self.ledger._reserve(db,tenant,job_id,'premium_credits',premium)
        audit(db,tenant,'control','credits.reserved',{'job':job_id,'production_seconds':seconds,'premium_credits':premium})

    def authorize_resume(self, principal, job):
        with self.jobs.connection() as db:
            if not db.execute('SELECT 1 FROM saas_subscriptions WHERE tenant=?', (principal.tenant_id,)).fetchone():
                if 'platform:admin' not in principal.scopes:
                    raise AuthorizationError('customer resume requires a funded configurable SaaS plan')
                return self.legacy.authorize_resume(principal,job)
            self.ledger.active(db,principal.tenant_id)
            if not db.execute("SELECT 1 FROM credit_holds WHERE job=? AND tenant=? AND state='active'", (job['id'],principal.tenant_id)).fetchone():
                raise AuthorizationError('closed allowance reservation requires explicit audited replacement')

    def complete(self, tenant, job):
        self.ledger.complete(tenant,job)

    def complete_in_db(self, db, tenant, job, actor='control'):
        self.ledger.complete_in_db(db,tenant,job,actor)

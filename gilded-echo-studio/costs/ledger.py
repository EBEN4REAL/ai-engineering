"""SQLite ledger. BEGIN IMMEDIATE serializes admission and reservations across processes.

Pending and uncertain operations retain their full exposure and quota allocations.
They never expire automatically: process death is not evidence of no provider charge.
"""
from contextlib import contextmanager
from decimal import ROUND_FLOOR
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from errors import ProductionError
from costs.pricing import ROOT, Registry, decimal, dollars, money


class FinancialStop(ProductionError):
    pass


def utcnow():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='microseconds')


def quantities(units):
    return {str(k): str(decimal(v)) for k, v in units.items()}


class Ledger:
    def __init__(self, path=None, policy_path=None, registry_path=None, clock=utcnow):
        self.path = Path(path or os.environ.get('GILDED_ECHO_FINANCE_DB', ROOT / 'output/finance/ledger.sqlite3'))
        self.policy = json.loads(Path(policy_path or os.environ.get('GILDED_ECHO_FINANCIAL_POLICY', ROOT / 'config/financial_policy.v1.json')).read_text())
        self.registry = Registry(registry_path or os.environ.get('GILDED_ECHO_PRICING_REGISTRY'))
        self.clock = clock
        if self.policy.get('schema_version') != 1:
            raise ValueError('financial policy schema must be 1')
        for key in ('production_budget_usd', 'daily_budget_usd', 'monthly_budget_usd'):
            money(self.policy[key])
        for key in ('max_execution_seconds', 'max_stage_seconds', 'max_concurrent_jobs', 'global_max_concurrent_jobs'):
            if int(self.policy[key]) < 1:
                raise ValueError(f'{key} must be positive')
        if int(self.policy['max_retries']) < 0:
            raise ValueError('max_retries cannot be negative')
        for scope in ('operation_limits', 'daily_limits', 'monthly_limits'):
            for value in self.policy[scope].values():
                decimal(value)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS pricing_versions(version TEXT PRIMARY KEY,sha256 TEXT NOT NULL,snapshot TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS productions(
              id TEXT PRIMARY KEY, tenant TEXT NOT NULL, root TEXT NOT NULL,
              created TEXT NOT NULL, budget INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'ready', reason TEXT);
            CREATE TABLE IF NOT EXISTS jobs(
              id TEXT PRIMARY KEY, production TEXT NOT NULL, stage TEXT NOT NULL,
              created TEXT NOT NULL, status TEXT NOT NULL, deadline REAL NOT NULL,
              pid INTEGER NOT NULL, identity TEXT);
            CREATE TABLE IF NOT EXISTS reservations(
              id TEXT PRIMARY KEY, production TEXT NOT NULL, job TEXT, stage TEXT NOT NULL,
              provider TEXT NOT NULL, kind TEXT NOT NULL, billing TEXT NOT NULL,
              created TEXT NOT NULL, status TEXT NOT NULL, reserved INTEGER NOT NULL,
              units TEXT NOT NULL, used_units TEXT, actual INTEGER, estimate INTEGER,
              pricing TEXT NOT NULL, idempotency_key TEXT, metadata TEXT NOT NULL,
              UNIQUE(production,idempotency_key));
            CREATE TABLE IF NOT EXISTS controls(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, created TEXT, actor TEXT, action TEXT,
              production TEXT, details TEXT);
            CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, created TEXT, production TEXT,
              reason TEXT, details TEXT);
            CREATE INDEX IF NOT EXISTS reservation_prod ON reservations(production);
            CREATE INDEX IF NOT EXISTS reservation_created ON reservations(created);
            ''')
        os.chmod(self.path,0o600)
        with self.transaction() as db:
            version=self.registry.data['version']
            old=db.execute('SELECT sha256 FROM pricing_versions WHERE version=?',(version,)).fetchone()
            if old and old['sha256']!=self.registry.digest:
                raise ValueError('pricing registry version already exists with different content; increment its version')
            db.execute('INSERT OR IGNORE INTO pricing_versions VALUES(?,?,?)',
                       (version,self.registry.digest,json.dumps(self.registry.snapshot())))

    def _open(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=30000')
        return db

    @contextmanager
    def connect(self):
        db = self._open()
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        db = self._open()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def register(self, production, root, tenant='local', budget_usd=None):
        with self.transaction() as db:
            old = db.execute('SELECT * FROM productions WHERE id=?', (production,)).fetchone()
            if old and (old['tenant'] != tenant or Path(old['root']).resolve() != Path(root).resolve()):
                raise FinancialStop('production ID already belongs to another tenant or output folder')
            db.execute('INSERT OR IGNORE INTO productions(id,tenant,root,created,budget) VALUES(?,?,?,?,?)',
                       (production, tenant, str(Path(root).resolve()), self.clock(), money(min(decimal(budget_usd),decimal(self.policy['production_budget_usd'])) if budget_usd is not None else self.policy['production_budget_usd'])))
        return production

    def _check(self, db, production, new_job=False):
        row = db.execute('SELECT * FROM productions WHERE id=?', (production,)).fetchone()
        if row is None:
            raise FinancialStop('unregistered production')
        controls = {r['key']: json.loads(r['value']) for r in db.execute('SELECT * FROM controls')}
        if controls.get('kill:' + production):
            raise FinancialStop('administrative production kill switch is active')
        if row['state'] == 'blocked':
            raise FinancialStop(row['reason'] or 'production is financially blocked')
        if new_job and controls.get('suspend_new_jobs'):
            raise FinancialStop('new production jobs are suspended by an administrator')
        if new_job:
            active = db.execute("SELECT j.*, p.tenant FROM jobs j JOIN productions p ON p.id=j.production WHERE j.status='running'").fetchall()
            if len(active) >= self.policy['global_max_concurrent_jobs'] or sum(r['tenant'] == row['tenant'] for r in active) >= self.policy['max_concurrent_jobs']:
                raise FinancialStop('concurrent production job limit reached; retry after an active job finishes')
        return row

    def check(self, production, job=None):
        with self.transaction() as db:
            self._check(db, production)
            if job:
                row = db.execute('SELECT * FROM jobs WHERE id=? AND production=?', (job, production)).fetchone()
                if row is None or row['status'] != 'running':
                    raise FinancialStop('production job is no longer active')
                if time.time() >= row['deadline']:
                    raise FinancialStop('maximum production execution duration exhausted')

    def start_job(self, production, stage, max_seconds=None):
        import lifecycle
        ident = lifecycle.process_identity(os.getpid())
        with self.transaction() as db:
            prod=self._check(db, production, new_job=True)
            spent = decimal(0)
            # Cumulative stage wall time includes failures and prior CLI invocations.
            for r in db.execute("SELECT used_units,units,status FROM reservations WHERE production=? AND kind='stage'", (production,)):
                units = r['units'] if r['status'] in ('pending','uncertain') else r['used_units']
                if units:
                    spent += decimal(json.loads(units).get('wall_seconds', 0))
            remaining = decimal(self.policy['max_execution_seconds']) - spent
            if remaining <= 0:
                raise FinancialStop('maximum cumulative production duration exhausted')
            seconds = min(remaining, decimal(self.policy['max_stage_seconds']))
            if max_seconds is not None:
                if decimal(max_seconds)<=0:
                    raise ValueError('stage execution bound must be positive')
                seconds=min(seconds,decimal(max_seconds))
            now=self.clock()
            rows=db.execute("SELECT r.* FROM reservations r JOIN productions p ON p.id=r.production WHERE p.tenant=?",(prod['tenant'],)).fetchall()
            def wall_used(selected):
                return sum((decimal(json.loads(r['units'] if r['status'] in ('pending','uncertain') else r['used_units'] or '{}').get('wall_seconds',0))
                            for r in selected), decimal(0))
            production_limit=self.policy['operation_limits'].get('wall_seconds')
            if production_limit is not None:
                seconds=min(seconds,decimal(production_limit)-wall_used(r for r in rows if r['production']==production))
            for scope,prefix in (('daily',10),('monthly',7)):
                limit=self.policy[scope+'_limits'].get('wall_seconds')
                if limit is None:
                    continue
                used=wall_used(r for r in rows if r['created'][:prefix]==now[:prefix] or r['status'] in ('pending','uncertain'))
                seconds=min(seconds,decimal(limit)-used)
            # Reservations use decimal quantities; binary subtraction can make
            # spent + remaining exceed the unchanged cap by a fraction of a ns.
            seconds=seconds.quantize(decimal('0.000001'),rounding=ROUND_FLOOR)
            if seconds<=0:
                raise FinancialStop('production, daily or monthly execution duration exhausted')
            seconds=float(seconds)
            job = uuid.uuid4().hex
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                       (job, production, stage, self.clock(), 'running', time.time() + seconds,
                        os.getpid(), json.dumps(ident)))
            return job, seconds

    def finish_job(self, job, status):
        with self.transaction() as db:
            db.execute("UPDATE jobs SET status=? WHERE id=? AND status='running'", (status, job))

    def _exposure(self, row):
        return row['reserved'] if row['status'] in ('pending', 'uncertain') else (row['actual'] if row['actual'] is not None else row['estimate'] or 0)

    def reserve(self, production, stage, provider, kind, units, *, billing='local', job=None,
                idempotency_key=None, metadata=None, attempt=0, premium_authorized=False):
        units = quantities(units)
        request_metric = {'llm':'llm_requests','vision':'vision_requests','image_generation':'image_generation_requests',
                          'video_generation':'video_generation_requests','external_api':'api_requests'}.get(kind)
        if request_metric:
            units[request_metric] = str(max(decimal(units.get(request_metric,0)),decimal(1)))
        if kind == 'llm' and not all(k in units for k in ('input_tokens','output_tokens')):
            raise ValueError('LLM reservations require both input and output token upper bounds')
        if billing not in ('local', 'external', 'nonpremium'):
            raise ValueError('billing must be local, external, or nonpremium')
        if billing=='external' and kind in ('llm','vision','image_generation','video_generation','transcription','narration'):
            units['api_requests']=str(max(decimal(units.get('api_requests',0)),decimal(1)))
        if attempt < 0 or attempt > self.policy['max_retries']:
            self.block(production, 'maximum retry count exceeded')
            raise FinancialStop('maximum retry count exceeded')
        if attempt:
            units['retries'] = '1'
        if kind in ('image_generation', 'video_generation') and not (premium_authorized and self.policy['premium_generation_enabled']):
            self.block(production, 'premium AI generation is not authorized')
            raise FinancialStop('premium AI generation is not authorized')
        quote = self.registry.cloud_quote(units['wall_seconds']) if kind == 'stage' and billing == 'external' else self.registry.quote(provider, kind, units)
        if (billing == 'external' or (billing == 'nonpremium' and os.environ.get('GILDED_ECHO_EXECUTION_KIND')=='cloud')) and quote is None:
            self.block(production, 'external operation has no configured price; refusing unbounded spending')
            raise FinancialStop('external operation has no configured price; refusing unbounded spending')
        if billing == 'local':
            quote = 0
        reserved = quote or 0
        now = self.clock()
        try:
            with self.transaction() as db:
                prod = self._check(db, production)
                if kind in ('image_generation','video_generation'):
                    grant=db.execute('SELECT value FROM controls WHERE key=?',('premium:'+production,)).fetchone()
                    if grant is None or not json.loads(grant[0]):
                        raise FinancialStop('premium generation requires an audited production-specific administrative grant')
                if job:
                    active = db.execute("SELECT * FROM jobs WHERE id=? AND production=? AND status='running'", (job, production)).fetchone()
                    if active is None or time.time() >= active['deadline']:
                        raise FinancialStop('production job is inactive or past its deadline')
                if idempotency_key:
                    old = db.execute('SELECT * FROM reservations WHERE production=? AND idempotency_key=?', (production,idempotency_key)).fetchone()
                    if old:
                        raise FinancialStop('duplicate operation idempotency key; reconcile or reuse the prior operation instead of resubmitting')
                rows = db.execute('SELECT r.* FROM reservations r JOIN productions p ON p.id=r.production WHERE p.tenant=?', (prod['tenant'],)).fetchall()
                for scope, cap, selected in (
                    ('production', prod['budget'], [r for r in rows if r['production'] == production]),
                    ('daily', money(self.policy['daily_budget_usd']), [r for r in rows if r['created'][:10] == now[:10] or r['status'] in ('pending','uncertain')]),
                    ('monthly', money(self.policy['monthly_budget_usd']), [r for r in rows if r['created'][:7] == now[:7] or r['status'] in ('pending','uncertain')])):
                    total = sum(self._exposure(r) for r in selected)
                    if total + reserved > cap:
                        raise FinancialStop(f'{scope} monetary budget exhausted (including in-flight reservations)')
                    limits = self.policy['operation_limits' if scope == 'production' else scope + '_limits']
                    for metric, limit in limits.items():
                        used = sum((decimal(json.loads(r['units'] if r['status'] in ('pending','uncertain') else r['used_units'] or '{}').get(metric,0)) for r in selected), decimal(0))
                        if used + decimal(units.get(metric,0)) > decimal(limit):
                            raise FinancialStop(f'{scope} {metric} usage limit exhausted')
                ident = uuid.uuid4().hex
                db.execute('INSERT INTO reservations(id,production,job,stage,provider,kind,billing,created,status,reserved,units,pricing,idempotency_key,metadata) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (ident,production,job,stage,provider,kind,billing,now,'pending',reserved,json.dumps(units),json.dumps(self.registry.snapshot()),idempotency_key,json.dumps(metadata or {})))
                if prod['budget'] and sum(self._exposure(r) for r in rows if r['production']==production) + reserved >= prod['budget'] * self.policy['alert_fraction']:
                    db.execute('INSERT INTO alerts(created,production,reason,details) VALUES(?,?,?,?)', (now,production,'budget threshold reached',json.dumps({'reserved_usd':dollars(reserved)})))
                return ident
        except FinancialStop as exc:
            self.block(production, str(exc))
            raise

    def settle(self, reservation, used_units=None, *, actual_usd=None, failed=False, confirmed_no_charge=False, metadata=None):
        if confirmed_no_charge and not (metadata or {}).get('no_charge_evidence'):
            raise ValueError('releasing a failed charge requires no_charge_evidence')
        if actual_usd is not None and not ((metadata or {}).get('actual_cost_source') in ('provider_response','provider_invoice') and (metadata or {}).get('provider_reference')):
            raise ValueError('actual charges require provider/invoice evidence in actual_cost_source')
        overrun = None
        with self.transaction() as db:
            row = db.execute('SELECT * FROM reservations WHERE id=?', (reservation,)).fetchone()
            if row is None:
                raise ValueError('unknown reservation')
            if row['status'] not in ('pending','uncertain'):
                raise ValueError('reservation already reconciled')
            reserved_units = json.loads(row['units'])
            units = quantities(used_units if used_units is not None else reserved_units)
            # Attempts, retries, and request quotas cannot disappear on a failed request.
            for key, value in reserved_units.items():
                if key.endswith('_requests') or key in ('retries','production_starts'):
                    units[key] = str(max(decimal(value), decimal(units.get(key,0))))
            registry = object.__new__(Registry)
            registry.data = json.loads(row['pricing'])
            actual = money(actual_usd) if actual_usd is not None else None
            estimate = (0 if row['billing']=='local' or confirmed_no_charge else
                        registry.cloud_quote(units['wall_seconds']) if row['kind']=='stage' and row['billing']=='external' else
                        registry.quote(row['provider'],row['kind'],units))
            uncertain = failed and row['billing']=='external' and actual is None and not confirmed_no_charge
            status = 'uncertain' if uncertain else 'failed' if failed else 'completed'
            details = dict(json.loads(row['metadata']), **(metadata or {}))
            db.execute('UPDATE reservations SET status=?,used_units=?,actual=?,estimate=?,metadata=? WHERE id=?',
                       (status,json.dumps(units),actual,estimate,json.dumps(details),reservation))
            if (actual if actual is not None else estimate or 0) > row['reserved'] or any(decimal(v)>decimal(reserved_units.get(k,0)) for k,v in units.items() if k in self.policy['operation_limits']):
                overrun = row['production']
                db.execute("UPDATE productions SET state='blocked',reason=? WHERE id=?", ('operation exceeded its reservation; reconciliation recorded, further spending blocked',overrun))
                db.execute('INSERT INTO alerts(created,production,reason,details) VALUES(?,?,?,?)', (self.clock(),overrun,'reservation overrun',reservation))
        if overrun:
            self.checkpoint(overrun, 'operation exceeded reserved usage or charges')

    def block(self, production, reason):
        with self.transaction() as db:
            db.execute("UPDATE productions SET state='blocked',reason=? WHERE id=?", (reason,production))
            db.execute('INSERT INTO alerts(created,production,reason,details) VALUES(?,?,?,?)', (self.clock(),production,reason,'{}'))
        self.checkpoint(production, reason)

    def checkpoint(self, production, reason):
        from inference import atomic_json
        with self.connect() as db:
            row = db.execute('SELECT * FROM productions WHERE id=?', (production,)).fetchone()
            if row is None:
                return
            pending = [r[0] for r in db.execute("SELECT id FROM reservations WHERE production=? AND status IN ('pending','uncertain')", (production,))]
        path = Path(row['root']) / '.gilded_echo' / 'finance_checkpoint.json'
        atomic_json(path, dict(production_id=production, stopped_at=self.clock(),reason=reason,
                               outstanding_reservations=pending,
                               resume='An authorized administrator must reconcile outstanding exposure and raise the budget/limits or select a cheaper configuration, then resume. Completed media are preserved.'))

    def admin(self, action, *, actor, reason, production=None, amount=None, value=None):
        # This CLI is an operator boundary, not a customer API. OS file ownership
        # authorizes the local administrator; future HTTP handlers must authenticate
        # their administrator before calling this method.
        if not actor or not reason:
            raise ValueError('administrative actions require an actor and reason')
        if self.path.stat().st_uid != os.geteuid():
            raise PermissionError('only the finance database OS owner may administer it')
        with self.transaction() as db:
            if action!='suspend' and not db.execute('SELECT id FROM productions WHERE id=?',(production,)).fetchone():
                raise ValueError('unknown production')
            if action == 'topup':
                if amount is None or money(amount) <= 0:
                    raise ValueError('top-up must be positive')
                if not db.execute('SELECT id FROM productions WHERE id=?',(production,)).fetchone():
                    raise ValueError('unknown production')
                db.execute("UPDATE productions SET budget=budget+?,state='ready',reason=NULL WHERE id=?", (money(amount),production))
            elif action == 'resume':
                db.execute("UPDATE productions SET state='ready',reason=NULL WHERE id=?",(production,))
            elif action in ('kill','suspend','authorize-premium'):
                key = 'premium:' + production if action=='authorize-premium' else 'kill:' + production if action=='kill' else 'suspend_new_jobs'
                db.execute('INSERT OR REPLACE INTO controls VALUES(?,?)', (key,json.dumps(bool(value))))
            else:
                raise ValueError('unknown administrative action')
            db.execute('INSERT INTO audit(created,actor,action,production,details) VALUES(?,?,?,?,?)',
                       (self.clock(),actor,action,production,json.dumps(dict(reason=reason,amount=amount,value=value))))

    def recover_job(self, job, *, actor, reason):
        if not actor or not reason or self.path.stat().st_uid != os.geteuid():
            raise PermissionError('job recovery requires the database owner, actor, and reason')
        import lifecycle
        with self.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
            if row is None:
                raise ValueError('unknown job')
            ident = lifecycle.process_identity(row['pid'])
            if (ident and list(ident) == json.loads(row['identity'])) or (ident is None and lifecycle.pid_is_alive(row['pid'])):
                raise FinancialStop('job owner is still alive; use the production kill switch')
            db.execute("UPDATE jobs SET status='interrupted' WHERE id=?",(job,))
            db.execute("UPDATE reservations SET status='uncertain' WHERE job=? AND status='pending'",(job,))
            db.execute('INSERT INTO audit(created,actor,action,production,details) VALUES(?,?,?,?,?)',
                       (self.clock(),actor,'recover_job',row['production'],json.dumps({'reason':reason})))

    def relocate(self,production,new_root,*,tenant,actor,reason):
        """Trusted worker relocation after lease acquisition and financial quiescence.

        A new scratch path must not create a fresh budget or reset prior exposure.
        """
        if not actor or not reason or self.path.stat().st_uid!=os.geteuid():
            raise PermissionError('relocation requires the ledger owner and audit reason')
        with self.transaction() as db:
            row=db.execute('SELECT * FROM productions WHERE id=? AND tenant=?',(production,tenant)).fetchone()
            if row is None:
                raise FinancialStop('production identity belongs to another tenant')
            active=db.execute("SELECT count(*) FROM jobs WHERE production=? AND status='running'",(production,)).fetchone()[0]
            unresolved=db.execute("SELECT count(*) FROM reservations WHERE production=? AND status IN ('pending','uncertain')",(production,)).fetchone()[0]
            if active or unresolved:
                raise FinancialStop('cannot relocate while execution or paid exposure is unresolved')
            db.execute('UPDATE productions SET root=? WHERE id=?',(str(Path(new_root).resolve()),production))
            db.execute('INSERT INTO audit(created,actor,action,production,details) VALUES(?,?,?,?,?)',
                       (self.clock(),actor,'relocate',production,json.dumps({'old_root':row['root'],'new_root':str(Path(new_root).resolve()),'reason':reason})))

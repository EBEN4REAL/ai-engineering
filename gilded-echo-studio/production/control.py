"""Control-plane use cases for future FastAPI routes. No AI/FFmpeg imports.

Identity comes from an injected authenticator. Production config never supplies
credentials, customer authority, shell commands or worker environment variables.
"""
from dataclasses import asdict, replace
import hashlib
import hmac
from pathlib import Path

from costs.pricing import decimal
from production.contracts import (AuthorizationError,Conflict,Principal,ProductionRequest,StageSpec,validate_script)


class TokenAuthenticator:
    """Local/service bootstrap adapter; replace with OIDC in a customer SaaS.

    Mappings are injected by trusted configuration; tokens are hashed in memory.
    No token appears in job state, artifact metadata or logs.
    """
    def __init__(self,tokens):
        self.tokens=[(hashlib.sha256(token.encode()).digest(),principal) for token,principal in tokens.items()]
        if not tokens or any(len(token)<32 for token in tokens):
            raise ValueError('strong injected authentication tokens required')

    def authenticate(self,token):
        digest=hashlib.sha256(token.encode()).digest()
        for expected,principal in self.tokens:
            if hmac.compare_digest(expected,digest):
                return principal
        raise AuthorizationError('invalid authentication')


class BoundedSubscription:
    def __init__(self,max_budget_usd='1',max_stages=20,enabled=True):
        self.max_budget=decimal(max_budget_usd)
        self.max_stages=max_stages
        self.enabled=enabled

    def authorize(self,principal,budget_usd,stages):
        principal.require('production:create')
        if not self.enabled:
            raise AuthorizationError('subscription cannot initiate production')
        if not 0<decimal(budget_usd)<=self.max_budget or not 1<=len(stages)<=self.max_stages:
            raise AuthorizationError('production exceeds subscription allowance')


class ControlPlane:
    def __init__(self,jobs,artifacts,subscription=None,providers=None,resume_guard=None,access=None,rate_limiter=None,publication_gate=None):
        self.jobs,self.artifacts=jobs,artifacts
        self.subscription=subscription or BoundedSubscription()
        self.providers=providers or {'studio':{'voice','score','visuals','review','render','kit','shorts','package','qa','cost','compliance'},
                                     'thumbnail':{'thumbnail'}}
        self.resume_guard=resume_guard
        self.access,self.rate_limiter=access,rate_limiter
        self.publication_gate=publication_gate

    def _rate(self,principal,operation):
        if self.rate_limiter:
            self.rate_limiter.check(principal,operation)

    def _workspace(self,principal,workspace,scope,db=None):
        if self.access:
            if workspace:
                self.access.require(principal,workspace,scope,db)
            elif 'platform:admin' not in principal.scopes:
                raise AuthorizationError('customer resources require an authorized workspace')

    def create_project(self,principal,name,workspace_id=None):
        principal.require('project:write')
        self._rate(principal,'write')
        return self.jobs.create_project(principal.tenant_id,name,workspace_id,principal.subject,
            authorize=lambda db:self._workspace(principal,workspace_id,'project:write',db))

    def create_production(self,principal,request,idempotency_key=None):
        self._rate(principal,'create')
        project=self.jobs.project(request.project_id,principal.tenant_id)
        self._workspace(principal,project['workspace'],'production:create')
        if self.access:
            policy=self.access.settings(principal.tenant_id)
            if request.profile not in policy.get('allowed_profiles', ['eco','balanced','performance']) or request.retention_days>policy.get('retention_days',365):
                raise AuthorizationError('production exceeds tenant policy')
        self.subscription.authorize(principal,request.budget_usd,[s.name for s in request.stages])
        script=validate_script(request.script)
        if request.environment not in ('local','docker','linux-cpu','cloud-cpu','gpu','hosted') or request.profile not in ('eco','balanced','performance'):
            raise ValueError('unsupported execution environment/profile')
        if not 1<=request.retention_days<=365:
            raise ValueError('customer retention must be one to 365 days')
        if not request.final_approval_required:
            raise AuthorizationError('customer productions require final human approval')
        if (request.environment=='gpu' or any(stage.resource=='gpu' for stage in request.stages)) and 'platform:admin' not in principal.scopes:
            raise AuthorizationError('self-hosted GPU jobs require explicit platform authorization and verified costs')
        for stage in request.stages:
            if stage.name not in self.providers.get(stage.provider,set()):
                raise ValueError(f'no registered provider for stage {stage.name}')
            # Only provider-defined, bounded options cross into the worker.
            if stage.options and (stage.provider not in ('thumbnail',) or set(stage.options)-{'headline','image','kicker'}):
                raise ValueError('stage options are not allowed by this provider')
            if stage.provider=='thumbnail':
                image=stage.options.get('image')
                headline=stage.options.get('headline')
                if not isinstance(image,str) or not image.startswith('input://') or not isinstance(headline,str) or not 1<=len(headline)<=70:
                    raise ValueError('thumbnail requires a bounded headline and authorized input reference')
                from production.storage import relative_key
                relative_key(image[len('input://'):])
        def admission(db,tenant,config,job_id):
            self._workspace(principal,project['workspace'],'production:create',db)
            admit=getattr(self.subscription,'admit',None)
            if admit:
                admit(db,tenant,config,job_id=job_id)
            if self.access:
                from production.tenancy import audit
                audit(db,tenant,principal.subject,'production.admitted',{'job':job_id,'workspace':project['workspace']})
        key=self.jobs.create(principal.tenant_id,replace(request,script=script),idempotency_key,
                             admission=admission,actor=principal.subject)
        if self.jobs.get(key,principal.tenant_id)['state']=='pending':
            self.jobs.enqueue(key)
        return self.retrieve(principal,key)

    def _job(self,principal,job,scope='production:read'):
        principal.require(scope)
        row=self.jobs.get(job,principal.tenant_id)
        self._workspace(principal,row['workspace'],scope)
        return row

    def retrieve(self,principal,job):
        row=self._job(principal,job)
        # Never expose worker PIDs, filesystem paths, process identities or credentials.
        from production.security import redact
        return redact({k:row[k] for k in ('id','tenant','workspace','requested_by','project','state','desired','budget','environment','created','updated','progress','error','output_manifest','checkpoint')} | {
            'configuration':row['config'],
            'stages':[{k:s[k] for k in ('position','name','status','attempts','progress','checkpoint','usage','error')} for s in row['stages']]})

    def list_productions(self,principal,limit=100,offset=0):
        principal.require('production:read')
        result=[]
        for row in self.jobs.list(principal.tenant_id,limit,offset):
            try:
                result.append(self.retrieve(principal,row['id']))
            except AuthorizationError:
                continue
        return result

    def progress(self,principal,job,after=0):
        row=self._job(principal,job)
        from production.security import redact
        events=self.jobs.events(job,after)
        for event in events:
            import json
            event['payload']=json.loads(event['payload'])
            if event['kind']=='claimed':
                event['payload'].pop('worker',None)
        return redact({'job_id':job,'state':row['state'],'progress':row['progress'],'events':events})

    def cancel(self,principal,job):
        self._rate(principal,'write')
        self._job(principal,job,'production:cancel')
        self.jobs.request_stop(job,principal.tenant_id,'cancelled',actor=principal.subject)
        return self.retrieve(principal,job)

    def pause(self,principal,job):
        self._rate(principal,'write')
        self._job(principal,job,'production:cancel')
        self.jobs.request_stop(job,principal.tenant_id,'paused',actor=principal.subject)
        return self.retrieve(principal,job)

    def resume(self,principal,job,approved=False):
        self._rate(principal,'write')
        row=self._job(principal,job,'production:resume')
        if any(stage['status']!='completed' for stage in row['stages']):
            checker=getattr(self.subscription,'authorize_resume',None)
            if checker:
                checker(principal,row)
        if approved:
            principal.require('production:approve')
            if self.publication_gate and all(stage['status']=='completed' for stage in row['stages']):
                self.publication_gate(row)
        if self.resume_guard:
            self.resume_guard(job)
        complete=getattr(self.subscription,'complete_in_db',None)
        hook=(lambda db,tenant,key:complete(db,tenant,key,actor=principal.subject)) if complete else None
        self.jobs.resume(job,principal.tenant_id,approved,on_complete=hook,actor=principal.subject)
        return self.retrieve(principal,job)

    def artifacts_list(self,principal,job):
        self._job(principal,job,'artifact:read')
        return [{k:row[k] for k in ('id','name','sha256','bytes','kind','expires')} for row in self.artifacts.list(principal.tenant_id,job)
                if row['kind'] in ('deliverable','report','input')]

    def artifact_access(self,principal,job,artifact,expires=300):
        job_row=self._job(principal,job,'artifact:read')
        row=self.artifacts.get(artifact,principal.tenant_id,job)
        if row['kind'] not in ('deliverable','report','input'):
            raise AuthorizationError('internal checkpoint access denied')
        if self.publication_gate and row['kind']=='deliverable':
            self.publication_gate(job_row)
        return {'artifact_id':artifact,'access':self.artifacts.signed_get(artifact,principal.tenant_id,job,expires),
                'expires_in':expires,'sha256':row['sha256']}

    def cost_report(self,principal,job):
        self._job(principal,job,'production:read')
        rows=[r for r in self.artifacts.list(principal.tenant_id,job) if r['name']=='production/cost_report.json']
        if not rows:
            return {'job_id':job,'available':False}
        return {'job_id':job,'available':True,'artifact':{k:rows[-1][k] for k in ('id','sha256','bytes')}}

    def compliance_report(self,principal,job):
        self._job(principal,job,'production:read')
        names={'production/compliance_report.json','production/compliance_report.md','production/content_provenance.json'}
        rows=[r for r in self.artifacts.list(principal.tenant_id,job) if r['name'] in names and r['kind']=='report']
        return {'job_id':job,'available':len(rows)==3,'artifacts':[{k:r[k] for k in ('id','name','sha256','bytes')} for r in rows],
                'legal_clearance':False}

    def attach_input(self,principal,job,name,source):
        self._rate(principal,'upload')
        row=self._job(principal,job,'project:write')
        if row['state'] not in ('pending','queued','paused','awaiting_approval'):
            raise Conflict('input upload is unavailable while this production executes')
        from production.uploads import validated_upload
        with self.jobs.transaction() as db:
            # Keep workers from claiming the job while the private input snapshot commits.
            current=db.execute('SELECT state FROM jobs WHERE id=? AND tenant=?',(job,principal.tenant_id)).fetchone()
            if current['state'] not in ('pending','queued','paused','awaiting_approval'):
                raise Conflict('input upload is unavailable while this production executes')
            quota=db.execute('SELECT max_upload_bytes FROM tenant_limits WHERE tenant=?',(principal.tenant_id,)).fetchone()
            with validated_upload(source,name,max_bytes=quota[0] if quota else 30_000_000) as safe:
                return self.artifacts.put(principal.tenant_id,job,'inputs/'+name,safe,kind='input',retention_days=row['config']['retention_days'])


class StoredSubscriptions:
    """Durable plan entitlements; payment/webhook providers remain injected ports.

    Production counts include failed attempts. Resuming an existing job does not
    allocate another package. Admission executes inside the job-create transaction.
    """
    def __init__(self,jobs):
        self.jobs=jobs
        with jobs.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS subscriptions(tenant TEXT PRIMARY KEY,active INTEGER NOT NULL,max_budget TEXT NOT NULL,max_stages INTEGER NOT NULL,monthly_productions INTEGER NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS control_audit(created REAL,actor TEXT,tenant TEXT,action TEXT,details TEXT)')

    def update(self,principal,tenant,*,active,max_budget_usd='1',max_stages=20,monthly_productions=1,reason):
        import time
        import json
        from production.contracts import identifier
        identifier(tenant)
        if 'platform:admin' not in principal.scopes or not reason:
            raise AuthorizationError('platform administrator and an audit reason required')
        if decimal(max_budget_usd)<=0 or not 1<=max_stages<=20 or not 0<=monthly_productions<=100:
            raise ValueError('subscription allowance must be finite')
        with self.jobs.transaction() as db:
            db.execute('INSERT OR REPLACE INTO subscriptions VALUES(?,?,?,?,?)',(tenant,int(active),str(max_budget_usd),max_stages,monthly_productions))
            db.execute('INSERT INTO control_audit VALUES(?,?,?,?,?)',(time.time(),principal.subject,tenant,'subscription_updated',json.dumps({'reason':reason,'active':bool(active),'monthly_productions':monthly_productions})))

    def authorize(self,principal,budget_usd,stages):
        principal.require('production:create')
        if not 0<decimal(budget_usd) or not 1<=len(stages)<=20:
            raise AuthorizationError('invalid bounded production request')
        with self.jobs.connection() as db:
            row=db.execute('SELECT * FROM subscriptions WHERE tenant=?',(principal.tenant_id,)).fetchone()
        if row is None:
            # An explicitly authenticated local/platform operator may bootstrap
            # demonstrations; ordinary customer principals have no default plan.
            if 'platform:admin' in principal.scopes:
                BoundedSubscription().authorize(principal,budget_usd,stages)
                return
            raise AuthorizationError('active subscription required')
        if not row['active'] or decimal(budget_usd)>decimal(row['max_budget']) or len(stages)>row['max_stages']:
            raise AuthorizationError('subscription allowance exceeded or inactive')

    def admit(self,db,tenant,config,job_id=None):
        import datetime as dt
        row=db.execute('SELECT * FROM subscriptions WHERE tenant=?',(tenant,)).fetchone()
        if row is None:
            return  # only the authenticated bootstrap path can reach this branch
        if not row['active'] or decimal(config['budget_usd'])>decimal(row['max_budget']) or len(config['stages'])>row['max_stages']:
            raise AuthorizationError('subscription changed before admission')
        now=dt.datetime.now(dt.timezone.utc)
        month_start=now.replace(day=1,hour=0,minute=0,second=0,microsecond=0).timestamp()
        count=db.execute('SELECT count(*) FROM jobs WHERE tenant=? AND created>=?',(tenant,month_start)).fetchone()[0]
        if count>=row['monthly_productions']:
            raise AuthorizationError('monthly production allowance exhausted, including failed attempts')

    def authorize_resume(self,principal,job):
        with self.jobs.connection() as db:
            row=db.execute('SELECT * FROM subscriptions WHERE tenant=?',(principal.tenant_id,)).fetchone()
        if row is None and 'platform:admin' in principal.scopes:
            return
        if row is None or not row['active'] or decimal(job['budget'])>decimal(row['max_budget']):
            raise AuthorizationError('active entitled subscription required to resume execution')

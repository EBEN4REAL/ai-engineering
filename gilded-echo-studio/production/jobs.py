"""Durable single-authority job store with leases, fencing and audited transitions.

An expired lease is NEVER blindly retried: the previous owner may still be spending.
Recovery pauses/requires approval after ownership checks; financial exposure is retained.
"""
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from production.contracts import Conflict, State, identifier


class JobStore:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connection() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,name TEXT NOT NULL,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,project TEXT NOT NULL,
              state TEXT NOT NULL,desired TEXT,config TEXT NOT NULL,budget TEXT NOT NULL,environment TEXT NOT NULL,
              created REAL NOT NULL,updated REAL NOT NULL,worker TEXT,node TEXT,owner_pid INTEGER,owner_identity TEXT,
              child_pid INTEGER,child_identity TEXT,lease_until REAL,fence INTEGER NOT NULL DEFAULT 0,
              not_before REAL NOT NULL DEFAULT 0,error TEXT,output_manifest TEXT NOT NULL DEFAULT '{}',
              checkpoint TEXT NOT NULL DEFAULT '{}',idempotency_key TEXT,UNIQUE(tenant,idempotency_key));
            CREATE TABLE IF NOT EXISTS stages(job TEXT NOT NULL,position INTEGER NOT NULL,name TEXT NOT NULL,
              spec TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,progress REAL NOT NULL DEFAULT 0,
              checkpoint TEXT NOT NULL DEFAULT '{}',usage TEXT NOT NULL DEFAULT '{}',error TEXT,approved INTEGER NOT NULL DEFAULT 0,
              PRIMARY KEY(job,position));
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job TEXT NOT NULL,created REAL NOT NULL,
              kind TEXT NOT NULL,payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS job_queue ON jobs(state,not_before,created);
            CREATE TABLE IF NOT EXISTS tenant_limits(tenant TEXT PRIMARY KEY,max_running_jobs INTEGER NOT NULL,max_upload_bytes INTEGER NOT NULL);
            ''')
            for table, column in (('projects','workspace'),('projects','created_by'),('jobs','workspace'),('jobs','requested_by')):
                columns={r[1] for r in db.execute(f'PRAGMA table_info({table})')}
                if column not in columns:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT')
        os.chmod(self.path,0o600)

    @contextmanager
    def connection(self):
        db=sqlite3.connect(self.path,timeout=30,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=30000')
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _event(self,db,job,kind,payload):
        db.execute('INSERT INTO events(job,created,kind,payload) VALUES(?,?,?,?)',(job,time.time(),kind,json.dumps(payload)))

    def create_project(self,tenant,name,workspace=None,actor=None,authorize=None):
        identifier(tenant)
        if not name or len(name)>200:
            raise ValueError('project name required, up to 200 characters')
        key=uuid.uuid4().hex
        with self.transaction() as db:
            if authorize:
                authorize(db)
            db.execute('INSERT INTO projects(id,tenant,name,created,workspace,created_by) VALUES(?,?,?,?,?,?)',(key,tenant,name,time.time(),workspace,actor))
        return key

    def project(self, project, tenant):
        with self.connection() as db:
            row=db.execute('SELECT * FROM projects WHERE id=? AND tenant=?',(project,tenant)).fetchone()
            if not row:
                raise KeyError('project not found')
            return dict(row)

    def create(self,tenant,request,idempotency_key=None,admission=None,actor=None):
        if idempotency_key is not None:
            from production.security import reject_secrets
            if not isinstance(idempotency_key,str) or not 1<=len(idempotency_key)<=200 or any(ord(c)<33 or ord(c)>126 for c in idempotency_key):
                raise ValueError('bounded visible idempotency key required')
            reject_secrets(idempotency_key)
        config=asdict(request)
        with self.transaction() as db:
            project=db.execute('SELECT * FROM projects WHERE id=? AND tenant=?',(request.project_id,tenant)).fetchone()
            if not project:
                raise PermissionError('project not found or access denied')
            if idempotency_key:
                prior=db.execute('SELECT id,config FROM jobs WHERE tenant=? AND idempotency_key=?',(tenant,idempotency_key)).fetchone()
                if prior:
                    previous=json.loads(prior['config'])
                    previous.setdefault('reserved_output_seconds',None)
                    previous.setdefault('premium_credits',0)
                    if previous!=config:
                        raise Conflict('idempotency key belongs to a different production request')
                    return prior['id']
            key=uuid.uuid4().hex
            if admission:
                admission(db,tenant,config,job_id=key)
            now=time.time()
            db.execute('INSERT INTO jobs(id,tenant,project,state,config,budget,environment,created,updated,idempotency_key,workspace,requested_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (key,tenant,request.project_id,State.PENDING.value,json.dumps(config),request.budget_usd,request.environment,now,now,idempotency_key,project['workspace'],actor))
            for i,spec in enumerate(request.stages):
                db.execute('INSERT INTO stages(job,position,name,spec,status) VALUES(?,?,?,?,?)',(key,i,spec.name,json.dumps(asdict(spec)),'pending'))
            self._event(db,key,'created',{'environment':request.environment})
            return key

    def enqueue(self,job):
        with self.transaction() as db:
            row=db.execute('SELECT state FROM jobs WHERE id=?',(job,)).fetchone()
            if not row or row['state']!='pending':
                raise Conflict('only a pending job can be queued')
            db.execute("UPDATE jobs SET state='queued',updated=? WHERE id=?",(time.time(),job))
            self._event(db,job,'queued',{})

    def get(self,job,tenant=None):
        with self.connection() as db:
            row=db.execute('SELECT * FROM jobs WHERE id=?'+(' AND tenant=?' if tenant else ''),(job,tenant) if tenant else (job,)).fetchone()
            if not row:
                raise KeyError('production not found')
            result=dict(row)
            for key in ('config','output_manifest','checkpoint'):
                result[key]=json.loads(result[key])
            result['stages']=[dict(r) for r in db.execute('SELECT * FROM stages WHERE job=? ORDER BY position',(job,))]
            for stage in result['stages']:
                for key in ('spec','checkpoint','usage'):
                    stage[key]=json.loads(stage[key])
            result['progress']=sum(s['progress'] for s in result['stages'])/len(result['stages']) if result['stages'] else 0
            return result

    def list(self,tenant,limit=100,offset=0):
        if not 1<=limit<=100 or offset<0:
            raise ValueError('invalid pagination')
        with self.connection() as db:
            ids=[r[0] for r in db.execute('SELECT id FROM jobs WHERE tenant=? ORDER BY created DESC LIMIT ? OFFSET ?',(tenant,limit,offset))]
        return [self.get(key,tenant) for key in ids]

    def claim(self,worker,node,environments,resources,lease_seconds=30,capabilities=None):
        import lifecycle
        identity=lifecycle.process_identity(os.getpid())
        with self.transaction() as db:
            rows=db.execute("SELECT * FROM jobs WHERE state='queued' AND not_before<=? ORDER BY created",(time.time(),)).fetchall()
            for row in rows:
                quota=db.execute('SELECT max_running_jobs FROM tenant_limits WHERE tenant=?',(row['tenant'],)).fetchone()
                if quota and db.execute("SELECT count(*) FROM jobs WHERE tenant=? AND state='running'",(row['tenant'],)).fetchone()[0]>=quota[0]:
                    continue
                stage=db.execute("SELECT spec FROM stages WHERE job=? AND status!='completed' ORDER BY position LIMIT 1",(row['id'],)).fetchone()
                spec=json.loads(stage[0]) if stage else {'resource':'cpu'}
                if stage and capabilities is not None:
                    if spec['provider'] not in capabilities:
                        continue
                    enabled=capabilities[spec['provider']]
                    if enabled is not None and spec['name'] not in enabled:
                        continue
                if row['environment'] not in environments or spec['resource'] not in resources:
                    continue
                fence=row['fence']+1
                db.execute("UPDATE jobs SET state='running',worker=?,node=?,owner_pid=?,owner_identity=?,lease_until=?,fence=?,updated=? WHERE id=?",
                           (worker,node,os.getpid(),json.dumps(identity),time.time()+lease_seconds,fence,time.time(),row['id']))
                self._event(db,row['id'],'claimed',{'worker':worker,'fence':fence})
                return self.get_from_db(db,row['id'])
        return None

    def get_from_db(self,db,job):
        return dict(db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone())

    def _owned(self,db,job,worker,fence):
        row=db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
        if not row or row['state']!='running' or row['worker']!=worker or row['fence']!=fence:
            raise Conflict('worker lease has been fenced or released')
        return row

    def heartbeat(self,job,worker,fence,lease_seconds=30):
        with self.transaction() as db:
            row=self._owned(db,job,worker,fence)
            db.execute('UPDATE jobs SET lease_until=?,updated=? WHERE id=?',(time.time()+lease_seconds,time.time(),job))
            return row['desired']

    def child(self,job,worker,fence,pid,identity):
        with self.transaction() as db:
            self._owned(db,job,worker,fence)
            db.execute('UPDATE jobs SET child_pid=?,child_identity=? WHERE id=?',(pid,json.dumps(identity),job))

    def start_stage(self,job,worker,fence,position):
        with self.transaction() as db:
            self._owned(db,job,worker,fence)
            stage=db.execute('SELECT * FROM stages WHERE job=? AND position=?',(job,position)).fetchone()
            if stage['status']=='completed':
                raise Conflict('completed stage must not be executed again')
            spec=json.loads(stage['spec'])
            if spec['approval_before'] and not stage['approved']:
                return False
            if stage['attempts']>=spec['max_attempts']:
                raise Conflict('stage retry allowance exhausted')
            db.execute("UPDATE stages SET status='running',attempts=attempts+1,error=NULL WHERE job=? AND position=?",(job,position))
            self._event(db,job,'stage_started',{'stage':stage['name'],'attempt':stage['attempts']+1})
            return True

    def stage_progress(self,job,worker,fence,position,progress):
        with self.transaction() as db:
            self._owned(db,job,worker,fence)
            db.execute('UPDATE stages SET progress=max(progress,?) WHERE job=? AND position=?',(min(0.99,max(0,float(progress))),job,position))

    def stage_result(self,job,worker,fence,position,status,checkpoint,usage,error=None):
        with self.transaction() as db:
            self._owned(db,job,worker,fence)
            db.execute('UPDATE stages SET status=?,checkpoint=?,usage=?,error=?,progress=CASE WHEN ?=\'completed\' THEN 1 ELSE progress END WHERE job=? AND position=?',
                       (status,json.dumps(checkpoint),json.dumps(usage),error,status,job,position))
            db.execute('UPDATE jobs SET checkpoint=? WHERE id=?',(json.dumps(checkpoint),job))
            self._event(db,job,'stage_'+status,{'position':position,'error':error})

    def release(self,job,worker,fence,state,*,error=None,manifest=None,delay=0):
        with self.transaction() as db:
            row=self._owned(db,job,worker,fence)
            # A control request racing with completion wins before the lease is released.
            if row['desired'] in ('cancelled','paused'):
                state=row['desired']
            db.execute('UPDATE jobs SET state=?,desired=NULL,worker=NULL,owner_pid=NULL,owner_identity=NULL,child_pid=NULL,child_identity=NULL,lease_until=NULL,updated=?,not_before=?,error=?,output_manifest=? WHERE id=?',
                       (State(state).value,time.time(),time.time()+delay,error,json.dumps(manifest or json.loads(row['output_manifest'])),job))
            self._event(db,job,'state_changed',{'state':State(state).value,'error':error})

    def request_stop(self,job,tenant,state,actor=None):
        state=State(state)
        if state not in (State.CANCELLED,State.PAUSED):
            raise ValueError('stop state must be paused or cancelled')
        with self.transaction() as db:
            row=db.execute('SELECT * FROM jobs WHERE id=? AND tenant=?',(job,tenant)).fetchone()
            if not row:
                raise KeyError('production not found')
            if row['state']=='completed':
                raise Conflict('completed production cannot be stopped')
            field='desired' if row['state']=='running' else 'state'
            db.execute(f'UPDATE jobs SET {field}=?,updated=? WHERE id=?',(state.value,time.time(),job))
            self._event(db,job,'stop_requested',{'state':state.value,'actor':actor})

    def resume(self,job,tenant,approved=False,on_complete=None,actor=None):
        with self.transaction() as db:
            row=db.execute('SELECT * FROM jobs WHERE id=? AND tenant=?',(job,tenant)).fetchone()
            if not row or row['state'] not in ('paused','awaiting_approval','failed','cancelled'):
                raise Conflict('production is not resumable in its current state')
            if row['state']=='awaiting_approval' and not approved:
                raise Conflict('explicit approval is required')
            stages=db.execute("SELECT * FROM stages WHERE job=? AND status!='completed' ORDER BY position",(job,)).fetchall()
            if approved and stages:
                db.execute('UPDATE stages SET approved=1 WHERE job=? AND position=?',(job,stages[0]['position']))
            # Resuming does not reset attempts or erase retry history.
            for stage in stages:
                if stage['attempts']>=json.loads(stage['spec'])['max_attempts']:
                    raise Conflict('stage attempts exhausted; submit a new explicitly authorized production')
            state='completed' if not stages and approved else 'queued'
            db.execute("UPDATE stages SET status='pending' WHERE job=? AND status!='completed'",(job,))
            db.execute('UPDATE jobs SET state=?,desired=NULL,error=NULL,updated=?,fence=fence+1 WHERE id=?',(state,time.time(),job))
            if state=='completed' and on_complete:
                on_complete(db,tenant,job)
            self._event(db,job,'resumed',{'approved':approved,'state':state,'actor':actor})

    def recover_expired(self,node):
        import lifecycle
        recovered=[]
        with self.transaction() as db:
            for row in db.execute("SELECT * FROM jobs WHERE state='running' AND lease_until<?",(time.time(),)).fetchall():
                if row['node']!=node:
                    # A remote PID cannot be interpreted on this host. Fence it only
                    # through an authenticated central authority after remote shutdown.
                    continue
                owner=lifecycle.process_identity(row['owner_pid']) if row['owner_pid'] else None
                child=lifecycle.process_identity(row['child_pid']) if row['child_pid'] else None
                if (owner and list(owner)==json.loads(row['owner_identity'] or 'null')) or (owner is None and lifecycle.pid_is_alive(row['owner_pid'])):
                    continue
                if (child and list(child)==json.loads(row['child_identity'] or 'null')) or (child is None and lifecycle.pid_is_alive(row['child_pid'])):
                    continue
                db.execute("UPDATE jobs SET state='awaiting_approval',worker=NULL,fence=fence+1,error=?,updated=? WHERE id=?",
                           ('Worker lost; verify checkpoints and reconcile in-flight financial operations before resume',time.time(),row['id']))
                db.execute("UPDATE stages SET status='interrupted' WHERE job=? AND status='running'",(row['id'],))
                self._event(db,row['id'],'recovery_required',{})
                recovered.append(row['id'])
        return recovered

    def events(self,job,after=0):
        with self.connection() as db:
            return [dict(r) for r in db.execute('SELECT * FROM events WHERE job=? AND id>? ORDER BY id LIMIT 1000',(job,after))]

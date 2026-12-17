"""One-shot workers: claim a durable job, execute stages, checkpoint, then exit."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import tempfile
import time
import uuid

from costs.ledger import Ledger,FinancialStop
from production.contracts import StageContext,StageSpec,State,StopRequested,NeedsApproval,RetryableError
from production.execution import LocalExecution
from production.portability import publishable_json,resolve_inputs,transform
from production.providers import StudioProvider,ThumbnailProvider


@dataclass
class WorkerConfig:
    state_root: Path
    finance_db: Path
    environment: str='local'
    resources: tuple=('cpu','hosted')
    lease_seconds: int=30
    max_scratch_bytes: int=30_000_000_000
    keep_workspace: bool=False
    trusted_environment: dict=None

    def __post_init__(self):
        self.state_root=Path(self.state_root).resolve()
        self.finance_db=Path(self.finance_db).resolve()
        if self.max_scratch_bytes<=0 or self.lease_seconds<5:
            raise ValueError('positive scratch quota and at least five-second lease required')


class Worker:
    def __init__(self,jobs,artifacts,config,providers=None):
        self.jobs,self.artifacts,self.config=jobs,artifacts,config
        self.id=uuid.uuid4().hex
        self.node=os.environ.get('GILDED_ECHO_WORKER_NODE_ID') or socket.gethostname()
        self.providers=providers or {'studio':StudioProvider(LocalExecution()),'thumbnail':ThumbnailProvider()}
        self.stopping=False
        from production.credits import CreditLedger
        self.credits=CreditLedger(jobs)

    @staticmethod
    def _customer_video(path,root):
        return path==root/'production.mp4' or (path.parent==root/'shorts' and path.suffix=='.mp4')

    def _meter_outputs(self,job,workspace):
        import math
        from production.storage import checksum
        with self.jobs.connection() as db:
            if not db.execute('SELECT 1 FROM credit_holds WHERE tenant=? AND job=?',(job['tenant'],job['id'])).fetchone():
                return
        root=workspace/'production'
        for path in [root/'production.mp4',*(root/'shorts').glob('*.mp4')]:
            if not path.is_file() or path.is_symlink():
                continue
            duration=self._output_duration(path)
            if not math.isfinite(duration) or duration<=0:
                raise ValueError('generated output duration is invalid')
            self.credits.record_output(job['tenant'],job['id'],path.relative_to(root).as_posix(),checksum(path),math.ceil(duration))

    def _output_duration(self,path):
        import subprocess
        result=subprocess.run([(self.config.trusted_environment or {}).get('GILDED_ECHO_FFPROBE','ffprobe'),
            '-v','error','-protocol_whitelist','file,pipe','-show_entries','format=duration','-of','json',str(path)],
            check=True,capture_output=True,timeout=20)
        return float(json.loads(result.stdout)['format']['duration'])

    def _financial(self,job,root):
        options=self.config.trusted_environment or {}
        book=Ledger(self.config.finance_db,options.get('GILDED_ECHO_FINANCIAL_POLICY'),options.get('GILDED_ECHO_PRICING_REGISTRY'))
        with book.connect() as db:
            previous=db.execute('SELECT tenant,root FROM productions WHERE id=?',(job['id'],)).fetchone()
        if previous and previous['root']!=str(Path(root).resolve()):
            book.relocate(job['id'],root,tenant=job['tenant'],actor='worker:'+self.id,reason='Fenced worker acquired the durable job at a new scratch location')
        book.register(job['id'],root,job['tenant'],job['budget'])
        return book

    @contextmanager
    def _financial_context(self,job,root):
        from costs import runtime
        changes={**(self.config.trusted_environment or {}),'GILDED_ECHO_FINANCE_DB':str(self.config.finance_db.resolve()),
                 'GILDED_ECHO_FINANCE_PRODUCTION':job['id'],'GILDED_ECHO_TENANT_ID':job['tenant'],
                 'GILDED_ECHO_FINANCE_JOB':None,'GILDED_ECHO_FINANCE_STAGE':'checkpoint',
                 'GILDED_ECHO_COMPLIANCE_CONTEXT':'commercial_saas','GILDED_ECHO_RUN_DIR':str(Path(root).resolve())}
        old={key:os.environ.get(key) for key in changes}
        for key,value in changes.items():
            if value is None:
                os.environ.pop(key,None)
            else:
                os.environ[key]=value
        try:
            yield
        finally:
            for key,value in old.items():
                if value is None:
                    os.environ.pop(key,None)
                else:
                    os.environ[key]=value

    def _hydrate(self,job,workspace):
        for artifact in self.artifacts.list(job['tenant'],job['id']):
            if not artifact['name'].startswith(('production/','inputs/')):
                continue
            destination=workspace/artifact['name']
            if artifact['name'].startswith('production/') and destination.is_file() and not destination.is_symlink():
                # Completed local files may be newer than the last remotely committed
                # checkpoint after an upload failure. Never overwrite that retained work.
                continue
            self.artifacts.materialize(artifact['id'],job['tenant'],job['id'],destination)
            if artifact['name'].startswith('inputs/'):
                from compliance.provenance import atomic_json,sidecar
                import datetime as dt
                atomic_json(sidecar(destination),{'retrieved_at':dt.datetime.fromtimestamp(artifact['created'],dt.timezone.utc).isoformat(),
                    'retrieval_method':'authorized upload','source_sha256':artifact['sha256'],'downloaded_file_sha256':artifact['sha256'],
                    'download_url':None})
        # Resolve only validated path-bearing fields. Source URLs and prose are unchanged.
        for path in (workspace/'production').rglob('*.json'):
            if path.parent.name=='.gilded_echo' and path.name in ('compliance_reviews.json','runtime_licenses.json','asset_rights.json'):
                continue  # private evidence/hash chains must survive checkpointing byte-for-byte
            value=json.loads(path.read_text())
            hydrated=transform(value,workspace,materialize=True)
            if value!=hydrated:
                path.write_text(json.dumps(hydrated))
        script=dict(job['config']['script'],slug='production')
        script=resolve_inputs(script,workspace/'inputs')
        script_path=workspace/'request.json'
        script_path.write_text(json.dumps(script,indent=2))
        return script_path

    def _checkpoint(self,job,workspace,*,index_content=True):
        from compliance.reports import build_safe,delivery_file
        from compliance.provenance import digest
        script=json.loads((workspace/'request.json').read_text()) if (workspace/'request.json').is_file() else job['config']['script']
        from content.packages import write as write_publishing_package
        try:publishing=write_publishing_package(script,workspace/'production',job['id'])
        except Exception:
            build_safe(script,workspace/'production',job['id'],failure_reason='publishing package preparation failed')
            raise
        build_safe(script,workspace/'production',job['id'],binding_script_sha256=digest(job['config']['script']))
        from production.reporting import write as write_production_reports
        write_production_reports(script,workspace/'production',job['id'])
        files=[]
        total=0
        for path in (workspace/'production').rglob('*'):
            if not path.is_file() or path.is_symlink() or '.part' in path.name:
                continue
            rel=path.relative_to(workspace).as_posix()
            if '/.gilded_echo/' in rel and path.name not in ('finance_checkpoint.json','compliance_reviews.json','runtime_licenses.json','asset_rights.json','controlled_run.json'):
                continue
            total+=path.stat().st_size
            if total>self.config.max_scratch_bytes:
                raise PermissionError('production scratch storage limit exceeded')
            files.append((rel,path))
        for path in (workspace/'private-logs').glob('*.log'):
            if path.is_file() and not path.is_symlink():
                files.append((path.relative_to(workspace).as_posix(),path))
        manifest={'schema_version':1,'production_id':job['id'],'artifacts':[]}
        with tempfile.TemporaryDirectory(dir=workspace,prefix='manifest-') as temporary:
            for rel,path in files:
                source=path
                private_evidence=path.parent.name=='.gilded_echo' and path.name in ('compliance_reviews.json','runtime_licenses.json','asset_rights.json')
                if path.suffix=='.json' and not private_evidence:
                    source=Path(temporary)/uuid.uuid4().hex
                    source.write_text(json.dumps(publishable_json(path,workspace),indent=2,ensure_ascii=False,allow_nan=False))
                    # Retain the input mtime for byte-identical video checkpoint validation.
                    os.utime(source,ns=(path.stat().st_mtime_ns,path.stat().st_mtime_ns))
                name=path.name
                package_file=name=='publishing_manifest.json' or '/publishing/' in rel
                empty_package=package_file and not any(not i['master'].get('missing') for i in publishing['items'])
                kind=('checkpoint' if empty_package else 'private_log' if rel.startswith('private-logs/') else 'report' if name in ('production_manifest.json','performance_report.json','quality_report.json','preflight_report.json','cost_report.json','cost_report.md','qa_report.json','qa_report.md','compliance_report.json','compliance_report.md','content_provenance.json','attribution.json','attribution.csv','research_manifest.json','fact_check.md','publishing_schedule.md') else
                      'deliverable' if delivery_file(workspace/'production',path) else 'checkpoint')
                if self._customer_video(path,workspace/'production'):
                    from production.storage import checksum
                    with self.jobs.connection() as db:
                        managed=db.execute('SELECT 1 FROM credit_holds WHERE job=?',(job['id'],)).fetchone()
                        authorized=db.execute('SELECT 1 FROM output_usage WHERE job=? AND name=? AND sha=? AND authorized=1',
                            (job['id'],path.relative_to(workspace/'production').as_posix(),checksum(path))).fetchone()
                    if managed and not authorized:
                        kind='checkpoint'
                row=self.artifacts.put(job['tenant'],job['id'],rel,source,kind=kind,retention_days=job['config']['retention_days'])
                manifest['artifacts'].append({key:row[key] for key in ('id','name','sha256','bytes','kind')})
        if index_content and job.get('workspace') and any(not i['master'].get('missing') for i in publishing['items']):
            from content.service import ContentService
            from production.contracts import Principal
            try:
                principal=Principal(job['tenant'],job.get('requested_by') or 'local-worker',frozenset({'project:write','production:read'}))
                ContentService(self.jobs)._ingest(principal,job['workspace'],'job:'+job['id'],{'kind':'job','job_id':job['id']},job['config']['script'],publishing)
            except PermissionError:
                # A revoked membership must not grant new workspace access or discard the finished checkpoint.
                with self.jobs.transaction() as db:self.jobs._event(db,job['id'],'content_index_deferred',{'reason':'workspace authorization changed'})
        return manifest

    def _needs_financial_review(self,book,job):
        with book.connect() as db:
            row=db.execute('SELECT state FROM productions WHERE id=?',(job['id'],)).fetchone()
            pending=db.execute("SELECT count(*) FROM reservations WHERE production=? AND status IN ('pending','uncertain')",(job['id'],)).fetchone()[0]
        return pending or row['state']=='blocked'

    def run_once(self):
        capabilities={key:(provider.available_stages() if hasattr(provider,'available_stages') else None) for key,provider in self.providers.items()}
        claimed=self.jobs.claim(self.id,self.node,[self.config.environment],self.config.resources,self.config.lease_seconds,capabilities)
        if not claimed:
            return None
        job=self.jobs.get(claimed['id'])
        fence=job['fence']
        workspaces=Path(self.config.state_root)/'workspaces'
        workspaces.mkdir(parents=True,exist_ok=True,mode=0o700)
        # Stable scratch path is retained after an incomplete checkpoint and owned by
        # this job only. No user-controlled slug is used as a directory name.
        workspace=workspaces/job['id']
        workspace.mkdir(exist_ok=True,mode=0o700)
        root=workspace/'production'
        root.mkdir(exist_ok=True,mode=0o700)
        cache=Path(self.config.state_root)/'cache'/job['tenant']
        cache.mkdir(parents=True,exist_ok=True,mode=0o700)
        current=None
        manifest=job['output_manifest']
        committed=False
        checkpoint_in_progress=False
        last_scan=[0.0]
        def check():
            self.credits.check_job(job['tenant'],job['id'])
            if time.monotonic()-last_scan[0]>5:
                used=sum(p.stat().st_size for p in workspace.rglob('*') if p.is_file() and not p.is_symlink())
                last_scan[0]=time.monotonic()
                if used>self.config.max_scratch_bytes:
                    raise PermissionError('production scratch storage limit exceeded')
            desired=self.jobs.heartbeat(job['id'],self.id,fence,self.config.lease_seconds)
            if self.stopping:
                raise StopRequested(State.PAUSED)
            if desired:
                raise StopRequested(desired)
        def on_start(pid,identity):
            self.jobs.child(job['id'],self.id,fence,pid,identity)
        def progress(line):
            # Raw logs stay private. Only bounded numerical progress reaches clients.
            match=re.search(r'(\d+)/(\d+) shots rendered',line)
            if current is not None and match and int(match[2]):
                self.jobs.stage_progress(job['id'],self.id,fence,current,int(match[1])/int(match[2]))
        try:
            book=self._financial(job,root)
            with self._financial_context(job,root):
                script_path=self._hydrate(job,workspace)
                for stage in job['stages']:
                    check()
                    if stage['status']=='completed':
                        continue
                    current=stage['position']
                    if not self.jobs.start_stage(job['id'],self.id,fence,current):
                        self.jobs.release(job['id'],self.id,fence,State.AWAITING_APPROVAL,error='Stage requires human authorization',manifest=manifest)
                        committed=True
                        return job['id']
                    committed=False
                    spec=StageSpec(**stage['spec'])
                    if spec.provider not in self.providers:
                        raise NeedsApproval('Requested stage provider is not configured')
                    environment={**os.environ,**(self.config.trusted_environment or {}),
                        'GILDED_ECHO_OUTPUT_ROOT':str(workspace.resolve()),
                        'GILDED_ECHO_PRODUCTION_ID':job['id'],'GILDED_ECHO_TENANT_ID':job['tenant'],
                        'GILDED_ECHO_FINANCE_DB':str(Path(self.config.finance_db).resolve()),
                        'GILDED_ECHO_CONTROL_DB':str(self.jobs.path.resolve()),
                        'GILDED_ECHO_PROFILE':job['config']['profile'],
                        'GILDED_ECHO_PORTABLE_CACHE':'1','GILDED_ECHO_STAGE_MAX_SECONDS':str(spec.timeout_seconds),
                        'GILDED_ECHO_UNTRUSTED_MEDIA':'1',
                        'GILDED_ECHO_COMPLIANCE_CONTEXT':'commercial_saas',
                        'GILDED_ECHO_CACHE_ROOT':str((Path(self.config.state_root)/'cache'/job['tenant']).resolve())}
                    environment['GILDED_ECHO_RUN_DIR']=str(root.resolve())
                    context=StageContext(job['id'],job['tenant'],workspace,root,script_path,spec,environment,
                                         check,progress,on_start)
                    provider=self.providers[spec.provider]
                    if isinstance(provider,StudioProvider):
                        result=provider.execute(context)
                    else:
                        from costs import runtime as financial
                        with financial.stage(root,spec.name,max_seconds=spec.timeout_seconds):
                            result=provider.execute(context)
                    self._meter_outputs(job,workspace)
                    checkpoint_in_progress=True
                    manifest=self._checkpoint(job,workspace)
                    checkpoint_in_progress=False
                    committed=True
                    self.jobs.stage_result(job['id'],self.id,fence,current,'completed',result.checkpoint,result.resource_usage)
                state=State.AWAITING_APPROVAL if job['config']['final_approval_required'] else State.COMPLETED
                self.jobs.release(job['id'],self.id,fence,state,manifest=manifest)
        except BaseException as exc:
            # Account for a completed/partial playable output even when its stage
            # fails after writing it. Measurement never starts another paid call.
            try:
                self._meter_outputs(job,workspace)
            except Exception:
                pass  # unadmitted/unreadable outputs remain private checkpoints
            # Preserve data even if a stage fails or a cancellation interrupts encoding.
            try:
                if checkpoint_in_progress:
                    raise NeedsApproval('Prior checkpoint transfer is unresolved')
                with self._financial_context(job,workspace/'production'):
                    manifest=self._checkpoint(job,workspace)
                    committed=True
            except Exception:
                committed=False
            if isinstance(exc,StopRequested):
                state=exc.state
            elif isinstance(exc,(NeedsApproval,FinancialStop)):
                state=State.AWAITING_APPROVAL
            elif isinstance(exc,RetryableError) and current is not None:
                book=self._financial(job,workspace/'production')
                row=self.jobs.get(job['id'])['stages'][current]
                state=(State.QUEUED if row['attempts']<row['spec']['max_attempts'] and not self._needs_financial_review(book,job) else State.AWAITING_APPROVAL)
            else:
                try:
                    state=State.AWAITING_APPROVAL if self._needs_financial_review(book,job) else State.FAILED
                except (UnboundLocalError,Exception):
                    state=State.FAILED
            message=('Stage interrupted; completed checkpoints preserved' if isinstance(exc,StopRequested) else
                     str(exc) if isinstance(exc,(NeedsApproval,FinancialStop)) else f'{type(exc).__name__}: stage failed; inspect private worker logs')
            if not committed:
                state=State.AWAITING_APPROVAL
                message='Checkpoint upload incomplete; workspace retained. Reconcile storage and financial exposure before resume.'
            if current is not None:
                self.jobs.stage_result(job['id'],self.id,fence,current,'interrupted' if isinstance(exc,StopRequested) else 'failed',
                                       {'artifacts_committed':committed},{},message)
            self.jobs.release(job['id'],self.id,fence,state,error=message,manifest=manifest,
                              delay=2 if state==State.QUEUED else 0)
            if isinstance(exc,(KeyboardInterrupt,SystemExit)):
                raise
        finally:
            if committed and not self.config.keep_workspace:
                shutil.rmtree(workspace)
        return job['id']

    def run(self,idle_seconds=0,max_jobs=1):
        import math
        if not math.isfinite(idle_seconds) or not 0<=idle_seconds<=300 or not 1<=max_jobs<=100:
            raise ValueError('worker invocations require finite job and idle limits')
        old={}
        def stop(signum,frame):
            self.stopping=True
        for sig in (signal.SIGTERM,signal.SIGINT):
            old[sig]=signal.signal(sig,stop)
        try:
            count=0
            idle_since=time.monotonic()
            while not self.stopping and count<max_jobs:
                job=self.run_once()
                if job:
                    count+=1
                    idle_since=time.monotonic()
                elif time.monotonic()-idle_since>=idle_seconds:
                    break
                else:
                    time.sleep(min(0.5,idle_seconds))
            return count
        finally:
            for sig,handler in old.items():
                signal.signal(sig,handler)

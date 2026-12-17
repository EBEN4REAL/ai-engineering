"""Execution adapters for the existing engine and future normalized hosted inference."""
import hashlib
import json
from pathlib import Path
import sys

from costs import runtime as financial
from production.contracts import StageResult,NeedsApproval,StageContext
from production.portability import resolve_inputs

ROOT=Path(__file__).resolve().parents[1]


class StudioProvider:
    def __init__(self,backend):
        self.backend=backend

    def available_stages(self):
        import importlib.util
        if not (ROOT/'studio.py').exists():
            return set()
        names={'voice','score','visuals','review','render','kit','shorts','package','qa','cost','compliance'}
        if importlib.util.find_spec('kokoro') is None:
            names-={'voice','shorts'}
        return names

    def execute(self,context):
        allowed={'voice','score','visuals','review','render','kit','shorts','package','qa','cost','compliance'}
        if context.stage.name not in allowed:
            raise ValueError('unsupported studio stage')
        command=[sys.executable,str(ROOT/'studio.py'),str(context.script_path),context.stage.name,
                 '--profile',context.environment['GILDED_ECHO_PROFILE']]
        if context.stage.name=='visuals':
            contact=context.environment.get('GILDED_ECHO_WIKIMEDIA_CONTACT')
            if contact:command+=['--contact',contact]
        compliance_stop=context.production_root/'.gilded_echo/compliance_stop.json'
        compliance_stop.unlink(missing_ok=True)
        for marker in ('preflight_stop.json','quality_stop.json'):(context.production_root/'.gilded_echo'/marker).unlink(missing_ok=True)
        code=self.backend.run(command,environment=context.environment,cwd=ROOT,
            timeout=context.stage.timeout_seconds,check_control=context.check_control,progress=context.progress,
            log_path=context.workspace/'private-logs'/f'{context.stage.name}.log',on_start=context.on_start)
        report=context.production_root/'cost_report.json'
        if code:
            if any((context.production_root/'.gilded_echo'/marker).is_file() for marker in ('preflight_stop.json','quality_stop.json')):
                raise NeedsApproval('Preflight or quality checks stopped production; see the saved reports. No automatic expensive retry.')
            if compliance_stop.is_file():
                raise NeedsApproval('Commercial provider terms review is required; see compliance package and private stage log')
            if report.exists():
                value=json.loads(report.read_text())
                if value.get('financial_state')=='blocked' or value.get('outstanding_operations'):
                    raise NeedsApproval('Financial reconciliation or an authorized budget change is required')
            raise RuntimeError(f'production stage {context.stage.name} failed with exit code {code}')
        usage={}
        log=context.production_root/'production_log.json'
        if log.exists():
            entries=json.loads(log.read_text())
            usage=next((row for row in reversed(entries) if row['step']==context.stage.name),{})
            usage={key:value for key,value in usage.items() if key in ('seconds','cpu_seconds','peak_rss_mb','profile')}
        if context.stage.name=='qa':
            qa=context.production_root/'qa/qa_report.json'
            if qa.exists() and json.loads(qa.read_text()).get('status')=='BLOCKED':
                raise NeedsApproval('Editorial, licensing or media quality checks need review')
        return StageResult(checkpoint={'stage':context.stage.name,'engine_checkpoints':'production/render/*.key and beats/*.json'},resource_usage=usage)


class ThumbnailProvider:
    """Original deterministic thumbnail composition; input licences remain part of QA."""
    def execute(self,context):
        from PIL import Image,ImageDraw,ImageFont,ImageOps
        import settings
        reference=context.stage.options['image']
        if not isinstance(reference,str) or not reference.startswith('input://'):
            raise ValueError('thumbnail image must be an authorized input reference')
        image=resolve_inputs(reference,context.workspace/'inputs')
        out=context.production_root/'thumbnails'/'primary.jpg'
        out.parent.mkdir(exist_ok=True)
        with Image.open(image) as source:
            canvas=ImageOps.fit(source.convert('RGB'),(1920,1080))
        draw=ImageDraw.Draw(canvas)
        draw.rectangle((0,740,1920,1080),fill=(10,10,10))
        path,index=settings.font_file('bold')
        font=ImageFont.truetype(path,92,index=index)
        headline=context.stage.options['headline']
        if len(headline)>70:
            raise ValueError('thumbnail headline must be at most 70 characters')
        draw.text((90,800),headline,font=font,fill=(238,200,100))
        canvas.save(out,quality=95)
        from compliance.provenance import attach,atomic_json,checksum,runtime_use,derived
        from compliance.runtime import record_font_environment
        from compliance.runtime import record_software_environment
        import PIL
        record_font_environment()
        record_software_environment()
        runtime_use('render_environment','Pillow',provider_id='python-packages',version=PIL.__version__)
        asset={'id':'thumbnail-input-'+checksum(image),'provider':'user-supplied','kind':'image','title':'Thumbnail source',
               'local_path':str(image),'license':'UNKNOWN','source':None,'artist':None}
        attach(asset,image)
        derived(out,image,'Thumbnail crop/scale, color treatment and authored headline')
        atomic_json(context.production_root/'additional_assets.json',{'thumbnail-input':asset})
        return StageResult(outputs=['production/thumbnails/primary.jpg'])


class InferenceTransport:
    """Implement against a commercial provider's actual API and status lookup.

    submit(request, idempotency_key, limits) and lookup(idempotency_key) return a normalized
    receipt: {id, output, usage, cost_usd?}. None means UNKNOWN, never permission to retry.
    No concrete paid vendor is selected or invoked automatically.
    """
    def submit(self,request,idempotency_key,limits):
        raise NotImplementedError

    def lookup(self,idempotency_key):
        raise NotImplementedError


class HostedInference:
    def __init__(self,provider,kind,transport,premium_credit_cost=None):
        self.provider,self.kind,self.transport=provider,kind,transport
        self.premium_credit_cost=premium_credit_cost

    def run(self,context,request,upper_bounds,premium_authorized=False):
        from inference import atomic_json
        if not financial.active():
            raise PermissionError('hosted inference requires an admitted financial context')
        from compliance.registry import check_model
        from compliance.provenance import runtime_use
        check_model(self.provider)
        runtime_use('hosted_inference',self.provider,provider_id=self.provider,model_kind=self.kind)
        identity=json.dumps([context.tenant_id,context.job_id,context.stage.name,self.provider,self.kind,request,upper_bounds],sort_keys=True)
        key=hashlib.sha256(identity.encode()).hexdigest()
        path=context.production_root/'provider_receipts'/f'{key}.json'
        if path.exists():
            receipt=json.loads(path.read_text())
            if receipt.get('state')=='completed':
                self._reconcile(receipt)
                financial.cache_hit(self.provider,self.kind,upper_bounds)
                return receipt['response']['output']
            response=self.transport.lookup(key)
            if not response:
                raise NeedsApproval('Prior inference request is unresolved; no duplicate paid submission was made')
            self._reconcile({'reservation':receipt['reservation'],'response':response})
            atomic_json(path,{'state':'completed','reservation':receipt['reservation'],'response':response})
            return response['output']
        with financial.operation(self.provider,self.kind,upper_bounds,billing='external',idempotency_key=key,
                                 premium_authorized=premium_authorized) as usage:
            try:
                if self.kind in ('image_generation','video_generation') and context.environment.get('GILDED_ECHO_CONTROL_DB'):
                    from production.credits import CreditLedger
                    from production.jobs import JobStore
                    credits=CreditLedger(JobStore(context.environment['GILDED_ECHO_CONTROL_DB']))
                    if credits.check_job(context.tenant_id,context.job_id):
                        if self.premium_credit_cost is None:
                            raise NeedsApproval('Provider has no configured premium-credit conversion')
                        credits.premium(context.tenant_id,context.job_id,self.premium_credit_cost,key)
                atomic_json(path,{'state':'submitted','reservation':usage.reservation,'idempotency_key':key})
            except Exception:
                usage.record({},confirmed_no_charge=True,
                    no_charge_evidence='Trusted pre-submission code failed before transport.submit was invoked')
                raise
            response=self.transport.submit(request,key,upper_bounds)
            usage.record(response['usage'],actual_usd=response.get('cost_usd'),
                         actual_cost_source='provider_response',provider_reference=response['id'])
            # Preserve an expensive response before budget reconciliation can stop work.
            atomic_json(path,{'state':'completed','reservation':usage.reservation,'response':response})
            return response['output']

    def _reconcile(self,receipt):
        book=financial.ledger()
        with book.connect() as db:
            row=db.execute('SELECT status FROM reservations WHERE id=?',(receipt['reservation'],)).fetchone()
        if row is None:
            raise NeedsApproval('Receipt has no matching financial reservation')
        if row['status'] in ('pending','uncertain'):
            response=receipt['response']
            book.settle(receipt['reservation'],response['usage'],actual_usd=response.get('cost_usd'),
                metadata={'actual_cost_source':'provider_response','provider_reference':response['id']})

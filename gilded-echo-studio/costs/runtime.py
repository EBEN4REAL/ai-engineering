"""Production hooks. No finance context means library calls remain standalone.

Every studio stage enables this context; child rendering processes inherit its IDs.
Remote paid adapters must use operation(billing='external') and declared upper bounds.
"""
from contextlib import contextmanager
import functools
import json
import os
from pathlib import Path
import signal
import threading
import time
from urllib.parse import urlparse

from costs.ledger import FinancialStop, Ledger


@functools.lru_cache(maxsize=8)
def _ledger(path, policy, registry):
    return Ledger(path or None, policy or None, registry or None)


def ledger():
    return _ledger(*(os.environ.get(k, '') for k in ('GILDED_ECHO_FINANCE_DB','GILDED_ECHO_FINANCIAL_POLICY','GILDED_ECHO_PRICING_REGISTRY')))


def active():
    return bool(os.environ.get('GILDED_ECHO_FINANCE_PRODUCTION'))


def check():
    if active():
        ledger().check(os.environ['GILDED_ECHO_FINANCE_PRODUCTION'], os.environ.get('GILDED_ECHO_FINANCE_JOB'))


def attach(root, slug):
    import hashlib
    production = os.environ.get('GILDED_ECHO_PRODUCTION_ID') or slug + '-' + hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:12]
    ledger().register(production, root, os.environ.get('GILDED_ECHO_TENANT_ID','local'),os.environ.get('GILDED_ECHO_PRODUCTION_BUDGET_USD'))
    os.environ['GILDED_ECHO_FINANCE_PRODUCTION'] = production
    return production


class Operation:
    def __init__(self, provider, kind, units, *, billing='local', attempt=0, metadata=None,
                 idempotency_key=None, premium_authorized=False):
        self.provider, self.kind, self.units = provider, kind, units
        self.billing, self.attempt, self.metadata = billing, attempt, metadata or {}
        self.idempotency_key, self.premium_authorized = idempotency_key, premium_authorized
        self.used, self.actual, self.confirmed_no_charge = None, None, False
        self.reservation = None

    def __enter__(self):
        if active():
            check()
            self.reservation = ledger().reserve(os.environ['GILDED_ECHO_FINANCE_PRODUCTION'],
                os.environ.get('GILDED_ECHO_FINANCE_STAGE','unassigned'), self.provider,self.kind,self.units,
                billing=self.billing, job=os.environ.get('GILDED_ECHO_FINANCE_JOB'),
                attempt=self.attempt, metadata=self.metadata,idempotency_key=self.idempotency_key,
                premium_authorized=self.premium_authorized)
        self.started = time.monotonic()
        return self

    def record(self, used_units=None, *, actual_usd=None, confirmed_no_charge=False, **metadata):
        self.used, self.actual = used_units, actual_usd
        self.confirmed_no_charge = confirmed_no_charge
        self.metadata.update(metadata)

    def __exit__(self, exc_type, exc, tb):
        if self.reservation:
            self.metadata['operation_seconds'] = round(time.monotonic()-self.started,6)
            if exc_type:
                self.metadata['failure_type'] = exc_type.__name__
            ledger().settle(self.reservation,self.used, actual_usd=self.actual,failed=exc_type is not None,
                            confirmed_no_charge=self.confirmed_no_charge, metadata=self.metadata)
            if exc_type is None:
                check()
        return False


def operation(provider, kind, units, **kwargs):
    return Operation(provider,kind,units,**kwargs)


def cache_hit(provider, kind, units=None):
    if active():
        with operation(provider,'cache_hit',{}, metadata={'avoided_kind':kind, 'avoided_units':units or {},
                      'savings_basis':'avoided usage only; no unobserved charge claimed'}) as op:
            op.record({})


@contextmanager
def stage(root, name, max_seconds=None):
    """Admit one bounded job, reserve worker capacity, and enforce operator stop controls."""
    if not active():
        yield
        return
    book = ledger()
    production = os.environ['GILDED_ECHO_FINANCE_PRODUCTION']
    job = None
    old = {k:os.environ.get(k) for k in ('GILDED_ECHO_FINANCE_JOB','GILDED_ECHO_FINANCE_STAGE')}
    stop = threading.Event()
    thread = None
    handler = None
    reason = []
    try:
        bound=max_seconds if max_seconds is not None else os.environ.get('GILDED_ECHO_STAGE_MAX_SECONDS')
        job, seconds = book.start_job(production,name,max_seconds=bound)
        os.environ['GILDED_ECHO_FINANCE_JOB'], os.environ['GILDED_ECHO_FINANCE_STAGE'] = job,name
        execution_kind = os.environ.get('GILDED_ECHO_EXECUTION_KIND','local')
        if execution_kind not in ('local','cloud'):
            raise ValueError('GILDED_ECHO_EXECUTION_KIND must be local or cloud')
        cloud = execution_kind == 'cloud'
        provider = book.registry.data['cloud_worker']['provider'] if cloud else 'local'
        with book.connect() as db:
            first=db.execute("SELECT count(*) FROM reservations WHERE production=? AND kind='stage'",(production,)).fetchone()[0]==0
        stage_units={'wall_seconds':seconds}
        if first:
            stage_units['production_starts']=1
        with operation(provider,'stage',stage_units,billing='external' if cloud else 'local') as op:
            started = time.monotonic()
            def guard():
                while not stop.wait(0.5):
                    try:
                        book.check(production,job)
                    except FinancialStop as exc:
                        if stop.is_set():
                            return
                        reason.append(str(exc))
                        os.kill(os.getpid(),signal.SIGUSR1)
                        return
            def interrupt(signum, frame):
                raise FinancialStop(reason[-1] if reason else 'production stopped by financial supervisor')
            if threading.current_thread() is threading.main_thread():
                handler = signal.signal(signal.SIGUSR1,interrupt)
                thread = threading.Thread(target=guard,daemon=True)
                thread.start()
            try:
                yield
                book.check(production,job)
            except BaseException:
                # Include application-owned child shutdown in the observed stage
                # duration rather than hiding failed-job cleanup from costs.
                import lifecycle
                lifecycle.stop_registered(Path(root))
                raise
            finally:
                stop.set()
                if thread:
                    thread.join(timeout=2)
                op.record(dict({'wall_seconds':round(time.monotonic()-started,6)},**({'production_starts':1} if first else {})))
        book.finish_job(job,'completed')
    except BaseException as exc:
        if job:
            book.finish_job(job,'blocked' if isinstance(exc,FinancialStop) else 'failed')
        if isinstance(exc,FinancialStop):
            if job:
                book.block(production,str(exc))
            else:
                book.checkpoint(production,str(exc))
        raise
    finally:
        stop.set()
        if handler is not None:
            signal.signal(signal.SIGUSR1,handler)
        for key,value in old.items():
            if value is None:
                os.environ.pop(key,None)
            else:
                os.environ[key]=value


def retry_delay(header,attempt):
    """Respect numeric/HTTP-date Retry-After without retrying before the provider permits."""
    import math
    from email.utils import parsedate_to_datetime
    delay=min(2**attempt,10)
    if not header:return delay
    try:requested=float(header)
    except (TypeError,ValueError):
        try:requested=parsedate_to_datetime(header).timestamp()-time.time()
        except (TypeError,ValueError,OverflowError):return delay
    return max(delay,requested) if math.isfinite(requested) and requested>=0 else delay


def _wait_retry(seconds):
    while seconds>0:
        check()
        interval=min(seconds,1)
        time.sleep(interval)
        seconds-=interval


def metered_session(session=None):
    import requests
    from requests.adapters import HTTPAdapter
    session = session or requests.Session()
    guarded=os.environ.get('GILDED_ECHO_UNTRUSTED_MEDIA')=='1'
    if guarded:
        from production.security import public_adapter_type
        HTTPAdapter=public_adapter_type()
        session.trust_env=False
        session.mount('https://',HTTPAdapter(max_retries=0))
        session.mount('http://',HTTPAdapter(max_retries=0))
    if not active():
        return session
    class Adapter(HTTPAdapter):
        def __init__(self):
            super().__init__(max_retries=0)
        def send(self, request, **kwargs):
            host = (urlparse(request.url).hostname or '').lower()
            provider = ('wikimedia' if host.endswith('.wikimedia.org') or host == 'wikimedia.org' else
                        'pixabay' if host.endswith('.pixabay.com') or host=='pixabay.com' else
                        'openverse' if host.endswith('.openverse.org') or host=='openverse.org' else 'external-media')
            for attempt in range(ledger().policy['max_retries']+1):
                delay=min(2**attempt,10)
                with operation(provider,'external_api',{'api_requests':1, 'api_requests:'+provider:1},
                               billing='nonpremium',attempt=attempt,metadata={'host':host,'method':request.method}) as op:
                    try:
                        response = super().send(request,**kwargs)
                        op.record({'api_requests':1, 'api_requests:'+provider:1},http_status=response.status_code)
                        if response.status_code >= 400:
                            op.metadata['http_failed'] = True
                        if response.status_code not in (429,500,502,503,504) or attempt == ledger().policy['max_retries']:
                            return response
                        delay=retry_delay(getattr(response,'headers',{}).get('Retry-After'),attempt)
                        response.close()
                    except requests.RequestException:
                        if attempt == ledger().policy['max_retries']:
                            raise
                _wait_retry(delay)
    session.mount('https://',Adapter())
    session.mount('http://',Adapter())
    return session


def http_get(url, **kwargs):
    import requests
    if not active() and os.environ.get('GILDED_ECHO_UNTRUSTED_MEDIA')!='1':
        return requests.get(url,**kwargs)
    with metered_session() as session:
        return session.get(url,**kwargs)


def record_usage(kind, units, *, provider='local', metadata=None, stage=None, job=None):
    """Trusted post-execution measurements; cannot authorize or hide paid operations."""
    if kind not in ('resource_sample','video_rendering','gpu_sample','memory_sample'):
        raise ValueError('post-execution measurements cannot authorize billable operations; use operation()')
    if not active():
        return
    book=ledger()
    import uuid
    from costs.ledger import quantities
    with book.transaction() as db:
        db.execute('INSERT INTO reservations(id,production,job,stage,provider,kind,billing,created,status,reserved,units,used_units,actual,estimate,pricing,metadata) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (uuid.uuid4().hex,os.environ['GILDED_ECHO_FINANCE_PRODUCTION'],job or os.environ.get('GILDED_ECHO_FINANCE_JOB'),
             stage or os.environ.get('GILDED_ECHO_FINANCE_STAGE','unassigned'),provider,kind,'local',book.clock(),
             'completed',0,'{}',json.dumps(quantities(units)),None,0,json.dumps(book.registry.snapshot()),json.dumps(metadata or {})))


def ai_billing():
    billing=os.environ.get('GILDED_ECHO_AI_BILLING','local')
    if billing not in ('local','external'):
        raise ValueError('GILDED_ECHO_AI_BILLING must be local or external')
    return billing


def token_usage(response,input_bound,output_bound):
    result,basis={},{}
    for field,attribute,bound in (('input_tokens','prompt_eval_count',input_bound),('output_tokens','eval_count',output_bound)):
        value=getattr(response,attribute,None)
        result[field]=bound if value is None else value
        basis[field]='reserved_upper_bound' if value is None else 'provider_reported'
    return result,basis

"""Payment-provider ports and a sandbox-only, durable reconciliation inbox.

No live payment adapter, HTTP webhook route or checkout is enabled. Real provider
signature schemes must be implemented separately; this HMAC format is test-only.
"""
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import time
from typing import Protocol

from production.contracts import AuthorizationError, Conflict, identifier
from production.tenancy import TenantAccess, audit, platform


@dataclass(frozen=True)
class PaymentEvent:
    event_id: str
    customer_id: str
    object_id: str
    kind: str
    sandbox: bool


@dataclass(frozen=True)
class ReconciledPayment:
    customer_id: str
    object_id: str
    revision: int
    status: str
    sandbox: bool
    facts: dict


class PaymentProvider(Protocol):
    name: str
    sandbox: bool
    def verify_webhook(self, raw: bytes, headers: dict) -> PaymentEvent: ...
    def reconcile(self, object_id: str) -> ReconciledPayment: ...


class SandboxPayments:
    name='local-sandbox'
    sandbox=True

    def __init__(self, secret, lookup, clock=time.time):
        if len(secret)<32:
            raise ValueError('strong injected sandbox signing secret required')
        self.secret,self.lookup,self.clock=secret,lookup,clock

    def verify_webhook(self, raw, headers):
        try:
            timestamp=int(headers['x-sandbox-timestamp'])
            signature=headers['x-sandbox-signature']
            expected=hmac.new(self.secret,str(timestamp).encode()+b'.'+raw,hashlib.sha256).hexdigest()
            if len(raw)>65536 or abs(self.clock()-timestamp)>300 or not hmac.compare_digest(expected,signature):
                raise ValueError
            value=json.loads(raw)
            if value.get('sandbox') is not True:
                raise ValueError
            event=PaymentEvent(**value)
            for key in (event.event_id,event.customer_id,event.object_id,event.kind):
                identifier(key)
            return event
        except (ValueError,KeyError,TypeError):
            raise AuthorizationError('invalid sandbox webhook') from None

    def reconcile(self, object_id):
        return self.lookup(object_id)


class BillingInbox:
    def __init__(self, jobs, provider):
        if provider.sandbox is not True:
            raise AuthorizationError('live billing is disabled')
        identifier(provider.name)
        self.jobs,self.provider=jobs,provider
        TenantAccess(jobs)
        with jobs.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS billing_accounts(provider TEXT NOT NULL,customer TEXT NOT NULL,tenant TEXT NOT NULL,PRIMARY KEY(provider,customer),UNIQUE(provider,tenant))')
            db.execute('CREATE TABLE IF NOT EXISTS billing_inbox(provider TEXT NOT NULL,event TEXT NOT NULL,digest TEXT NOT NULL,payload TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(provider,event))')
            db.execute('CREATE TABLE IF NOT EXISTS billing_versions(provider TEXT NOT NULL,object TEXT NOT NULL,customer TEXT NOT NULL,revision INTEGER NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(provider,object))')

    def bind(self, principal, tenant, customer):
        platform(principal);identifier(tenant);identifier(customer)
        with self.jobs.transaction() as db:
            prior=db.execute('SELECT tenant FROM billing_accounts WHERE provider=? AND customer=?',(self.provider.name,customer)).fetchone()
            if prior and prior['tenant']!=tenant:
                raise Conflict('provider customer cannot move across tenants')
            existing=db.execute('SELECT customer FROM billing_accounts WHERE provider=? AND tenant=?',(self.provider.name,tenant)).fetchone()
            if existing and existing['customer']!=customer:
                raise Conflict('tenant already has a different provider customer binding')
            db.execute('INSERT OR IGNORE INTO billing_accounts VALUES(?,?,?)',(self.provider.name,customer,tenant))
            audit(db,tenant,principal.subject,'billing.customer_bound',{'provider':self.provider.name,'customer':customer})

    def receive(self, raw, headers):
        if len(raw)>65536:
            raise ValueError('bounded webhook body required')
        event=self.provider.verify_webhook(raw,headers)
        if event.sandbox is not True:
            raise AuthorizationError('live events are disabled')
        digest=hashlib.sha256(raw).hexdigest()
        with self.jobs.transaction() as db:
            prior=db.execute('SELECT digest FROM billing_inbox WHERE provider=? AND event=?',(self.provider.name,event.event_id)).fetchone()
            if prior and prior[0]!=digest:
                raise Conflict('duplicate event ID changed content')
            db.execute("INSERT OR IGNORE INTO billing_inbox VALUES(?,?,?,?,'received',?)",(self.provider.name,event.event_id,digest,json.dumps(asdict(event)),time.time()))
        return event.event_id

    def process(self, event_id, apply):
        # Re-fetch canonical provider state. Webhook delivery order is not authority.
        with self.jobs.connection() as db:
            row=db.execute('SELECT * FROM billing_inbox WHERE provider=? AND event=?',(self.provider.name,event_id)).fetchone()
            if not row:
                raise KeyError('billing event not found')
            if row['state'] in ('processed','stale'):
                return row['state']
            event=PaymentEvent(**json.loads(row['payload']))
        current=self.provider.reconcile(event.object_id)
        if not isinstance(current,ReconciledPayment) or current.sandbox is not True or current.customer_id!=event.customer_id or current.object_id!=event.object_id or type(current.revision) is not int or current.revision<1:
            raise AuthorizationError('canonical payment reconciliation does not match the event')
        digest=hashlib.sha256(json.dumps(asdict(current),sort_keys=True,allow_nan=False).encode()).hexdigest()
        with self.jobs.transaction() as db:
            row=db.execute('SELECT state FROM billing_inbox WHERE provider=? AND event=?',(self.provider.name,event_id)).fetchone()
            if row['state'] in ('processed','stale'):
                return row['state']
            account=db.execute('SELECT tenant FROM billing_accounts WHERE provider=? AND customer=?',(self.provider.name,current.customer_id)).fetchone()
            if not account:
                raise AuthorizationError('trusted customer binding required; webhook metadata cannot select a tenant')
            prior=db.execute('SELECT * FROM billing_versions WHERE provider=? AND object=?',(self.provider.name,current.object_id)).fetchone()
            if prior and prior['customer']!=current.customer_id:
                raise AuthorizationError('canonical billing objects cannot move across customers')
            if prior and current.revision<=prior['revision']:
                if current.revision==prior['revision'] and digest!=prior['digest']:
                    raise Conflict('canonical payment version changed content')
                state='stale'
            else:
                apply(db,account['tenant'],current)  # atomic local effect + inbox acknowledgement
                db.execute('INSERT OR REPLACE INTO billing_versions VALUES(?,?,?,?,?)',(self.provider.name,current.object_id,current.customer_id,current.revision,digest))
                state='processed'
            db.execute('UPDATE billing_inbox SET state=? WHERE provider=? AND event=?',(state,self.provider.name,event_id))
            audit(db,account['tenant'],'billing-reconciler','billing.'+state,{'provider':self.provider.name,'event':event_id,'object':current.object_id,'revision':current.revision})
            return state

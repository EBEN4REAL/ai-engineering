"""Official API ports only. No platform network adapter or live OAuth is enabled."""
from dataclasses import dataclass,field
import datetime as dt
import hashlib
import json
import os
import secrets
import time
from typing import Protocol
import uuid

from production.contracts import AuthorizationError,Conflict
from production.tenancy import audit

OFFICIAL_DOCS={
 'youtube':'https://developers.google.com/youtube/data/reference/rest/v3/videos/insert',
 'facebook':'https://developers.facebook.com/documentation/video-api/guides/reels-publishing',
 'instagram':'https://developers.facebook.com/documentation/instagram-platform/content-publishing',
 'tiktok':'https://developers.tiktok.com/docs/en/content-posting-api-get-started'}
METRICS=frozenset({'impressions','views','click_through_rate','audience_retention','average_view_duration',
    'subscriber_growth','engagement','returning_viewers','shorts_performance','long_form_promotion'})


@dataclass(frozen=True)
class CredentialLease:
    access_token:str=field(repr=False)
    scopes:frozenset[str]
    expires_at:float
    account_reference:str


class CredentialStore(Protocol):
    def resolve(self,principal,channel,required_scopes:frozenset[str])->CredentialLease: ...
    def revoke(self,principal,channel)->None: ...


class OAuthProvider(Protocol):
    """Implement only with registered official clients, validated redirect URIs and PKCE."""
    def authorization_url(self,state,challenge,redirect_uri,scopes)->str: ...
    def exchange(self,code,verifier,redirect_uri)->CredentialLease: ...
    def refresh(self,credential_reference)->CredentialLease: ...


class OAuthState:
    def __init__(self,content):
        self.content=content
        with content.jobs.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS content_oauth_states(state_hash TEXT PRIMARY KEY,tenant TEXT NOT NULL,subject TEXT NOT NULL,channel TEXT NOT NULL,expires REAL NOT NULL,verifier TEXT NOT NULL,used INTEGER NOT NULL DEFAULT 0)')

    def begin(self,principal,channel):
        import base64
        with self.content.jobs.transaction() as db:
            self.content._channel(db,principal,channel,'production:approve')
            state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
            challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
            db.execute('INSERT INTO content_oauth_states VALUES(?,?,?,?,?,?,0)',(hashlib.sha256(state.encode()).hexdigest(),principal.tenant_id,principal.subject,channel,time.time()+600,verifier))
        return {'state':state,'code_challenge':challenge,'code_challenge_method':'S256','expires_in':600}

    def consume(self,principal,channel,state):
        with self.content.jobs.transaction() as db:
            self.content._channel(db,principal,channel,'production:approve')
            row=db.execute('SELECT * FROM content_oauth_states WHERE state_hash=? AND tenant=? AND subject=? AND channel=?',
                (hashlib.sha256(state.encode()).hexdigest(),principal.tenant_id,principal.subject,channel)).fetchone()
            if not row or row['used'] or row['expires']<=time.time():raise AuthorizationError('invalid, expired or reused OAuth state')
            db.execute('UPDATE content_oauth_states SET used=1,verifier=? WHERE state_hash=?',('',row['state_hash']))
            return row['verifier']


class EnvironmentCredentials:
    """Operator-injected references only; no customer-supplied env names or tokens in DB."""
    def __init__(self,content,bindings):
        self.content=content;self.bindings=bindings
        with content.jobs.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS content_credential_revocations(tenant TEXT NOT NULL,channel TEXT NOT NULL,revoked_at REAL NOT NULL,PRIMARY KEY(tenant,channel))')

    def resolve(self,principal,channel,required_scopes):
        with self.content.jobs.connection() as db:row=self.content._channel(db,principal,channel,'production:approve')
        binding=self.bindings.get((principal.tenant_id,row['workspace'],channel))
        with self.content.jobs.connection() as db:
            revoked=db.execute('SELECT revoked_at FROM content_credential_revocations WHERE tenant=? AND channel=?',(principal.tenant_id,channel)).fetchone()
        if not binding or (revoked and binding.get('authorized_at',0)<=revoked['revoked_at']):raise AuthorizationError('authorized credential reference required')
        scopes=frozenset(binding['scopes'])
        if not required_scopes<=scopes or binding['expires_at']<=time.time():raise AuthorizationError('credential scope expired or insufficient')
        token=os.environ.get(binding['access_token_env'])
        if not token:raise AuthorizationError('credential unavailable')
        profile=json.loads(row['profile'])
        if binding['account_reference']!=profile.get('account_reference'):raise AuthorizationError('credential account differs from channel')
        return CredentialLease(token,scopes,binding['expires_at'],binding['account_reference'])

    def revoke(self,principal,channel):
        with self.content.jobs.transaction() as db:
            self.content._channel(db,principal,channel,'production:approve')
            db.execute('INSERT OR REPLACE INTO content_credential_revocations VALUES(?,?,?)',(principal.tenant_id,channel,time.time()))
            db.execute("UPDATE content_publications SET state='needs_review' WHERE tenant=? AND channel=? AND state IN ('ready','retry')",(principal.tenant_id,channel))
            audit(db,principal.tenant_id,principal.subject,'content.credentials_revoked',{'channel':channel})


@dataclass(frozen=True)
class PublicationReceipt:
    remote_id:str
    state:str='processing'
    url:str|None=None
    verified:bool=False


class Publisher(Protocol):
    external:bool
    required_scopes:frozenset[str]
    def eligible(self,channel_profile)->bool: ...
    def submit(self,content,channel_profile,credentials,idempotency_key)->PublicationReceipt: ...
    def verify(self,remote_id,channel_profile,credentials)->PublicationReceipt: ...


class DefinitelyNotSubmitted(RuntimeError):
    """Adapter confirms no submission side effect, permitting a bounded retry."""


class PublishingUnavailable(RuntimeError):pass


class AnalyticsProvider(Protocol):
    def fetch(self,credentials,remote_id,metrics,start:dt.datetime,end:dt.datetime)->dict: ...


def analytics_unavailable(platform):
    if platform not in OFFICIAL_DOCS:raise ValueError('unsupported platform')
    return {'platform':platform,'available':False,'metrics':None,'reason':'No authorized official analytics adapter connected',
        'supported_metric_interfaces':sorted(METRICS),'observed_at':None}


class PublishingService:
    def __init__(self,content,credentials=None,publishers=None,*,allow_live=False,max_attempts=3):
        if not 1<=max_attempts<=5:raise ValueError('bounded publication retry policy required')
        self.content=content;self.credentials=credentials;self.publishers=publishers or {};self.allow_live=allow_live;self.max_attempts=max_attempts

    def _publication(self,db,principal,key):
        row=db.execute('SELECT * FROM content_publications WHERE id=? AND tenant=?',(key,principal.tenant_id)).fetchone()
        if not row:raise KeyError('publication not found')
        self.content.access.require(principal,row['workspace'],'production:approve',db)
        return dict(row)

    def _event(self,db,principal,key,kind,details):
        from production.security import redact
        db.execute('INSERT INTO content_publication_events(publication,tenant,created,kind,details) VALUES(?,?,?,?,?)',
            (key,principal.tenant_id,time.time(),kind,json.dumps(redact(details))))

    def approve(self,principal,content_id,channel,reason):
        if not reason or len(reason)>2000:raise ValueError('destination-specific human approval reason required')
        with self.content.jobs.connection() as db:
            item=self.content._item(db,principal,content_id,'production:approve');destination=self.content._channel(db,principal,channel,'production:approve')
        if item['workspace']!=destination['workspace'] or item['status']!='approved':raise Conflict('same-workspace current content approval required')
        self.content.check_source(principal,item)
        profile=json.loads(destination['profile']);payload=json.loads(item['payload'])
        if not profile.get('account_reference'):raise ValueError('identify the actual destination account before publication approval')
        if not profile.get('enabled',True) or not any(p['platform']==profile['platform'] for p in payload['platforms'].values()):raise ValueError('destination unavailable for this format')
        with self.content.jobs.transaction() as db:
            current=self.content._item(db,principal,content_id,'production:approve');target=self.content._channel(db,principal,channel,'production:approve')
            if current['fingerprint']!=item['fingerprint'] or current['status']!='approved' or target['revision']!=destination['revision']:raise Conflict('content/channel changed during approval')
            slot=db.execute("SELECT utc FROM content_slots WHERE tenant=? AND channel=? AND content=? AND status='scheduled'",(principal.tenant_id,channel,content_id)).fetchone()
            scheduled=slot['utc'] if slot else None
            approval=json.dumps({'actor':principal.subject,'reason':reason,'at':time.time(),'fingerprint':item['fingerprint'],'channel_revision':destination['revision'],'scheduled_utc':scheduled})
            prior=db.execute('SELECT * FROM content_publications WHERE tenant=? AND channel=? AND content=? AND fingerprint=?',(principal.tenant_id,channel,content_id,item['fingerprint'])).fetchone()
            if prior:
                timing_changed=json.loads(prior['approval']).get('scheduled_utc')!=scheduled
                if (prior['state']=='needs_review' or prior['state']=='ready' and timing_changed) and not prior['remote_id'] and prior['attempts']<self.max_attempts:
                    db.execute("UPDATE content_publications SET state='ready',channel_revision=?,approval=?,updated=? WHERE id=?",(destination['revision'],approval,time.time(),prior['id']))
                    self._event(db,principal,prior['id'],'reapproved',{'actor':principal.subject})
                    return {'id':prior['id'],'state':'ready','idempotent':True}
                return {'id':prior['id'],'state':prior['state'],'idempotent':True}
            key=uuid.uuid4().hex;now=time.time()
            db.execute('INSERT INTO content_publications(id,tenant,workspace,channel,content,fingerprint,channel_revision,state,approval,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (key,principal.tenant_id,item['workspace'],channel,content_id,item['fingerprint'],destination['revision'],'ready',approval,now,now))
            self._event(db,principal,key,'approved',{'actor':principal.subject,'fingerprint':item['fingerprint']})
        return {'id':key,'state':'ready','idempotent':False}

    def _context(self,principal,key):
        with self.content.jobs.connection() as db:
            row=self._publication(db,principal,key);item=self.content._item(db,principal,row['content'],'production:approve');channel=self.content._channel(db,principal,row['channel'],'production:approve')
        if item['status']!='approved' or item['fingerprint']!=row['fingerprint'] or channel['revision']!=row['channel_revision']:raise Conflict('publication approval is stale')
        profile=json.loads(channel['profile'])
        if not profile.get('enabled',True):raise Conflict('channel disabled')
        self.content.check_source(principal,item)
        publisher=self.publishers.get(profile['platform'])
        if not publisher or not self.credentials or not publisher.eligible(profile):raise PublishingUnavailable('No eligible authorized official adapter; export the ready-to-upload package')
        if publisher.external and not self.allow_live:raise PublishingUnavailable('Live publishing is disabled; use an upload package')
        if publisher.external:
            from compliance.registry import Registry,ComplianceStop
            registry=Registry();key=profile['platform']+'-publishing'
            issues=registry.issues(key,'commercial_saas')
            if issues:raise ComplianceStop('; '.join(issues))
        credential=self.credentials.resolve(principal,row['channel'],publisher.required_scopes)
        return row,item,profile,publisher,credential

    @staticmethod
    def _operation(publisher,platform,kind):
        import contextlib
        if not publisher.external:return contextlib.nullcontext()
        from costs import runtime
        if not runtime.active():raise PermissionError('external publication requires an admitted financial/usage context')
        return runtime.operation(platform+'-publishing',kind,{'api_requests':1},billing='external')

    def dispatch(self,principal,key):
        row,item,profile,publisher,credential=self._context(principal,key)
        if row['state']=='published':return self.status(principal,key)
        claim=uuid.uuid4().hex
        with self.content.jobs.transaction() as db:
            current=self._publication(db,principal,key)
            current_item=self.content._item(db,principal,row['content'],'production:approve')
            current_channel=self.content._channel(db,principal,row['channel'],'production:approve')
            if current_item['status']!='approved' or current_item['fingerprint']!=row['fingerprint'] or current_channel['revision']!=row['channel_revision']:
                raise Conflict('publication approval changed before submission')
            slot=db.execute("SELECT utc FROM content_slots WHERE tenant=? AND channel=? AND content=? AND status='scheduled'",(principal.tenant_id,row['channel'],row['content'])).fetchone()
            scheduled=slot['utc'] if slot else None
            if scheduled!=json.loads(current['approval']).get('scheduled_utc'):raise Conflict('calendar timing changed; review the current publication plan')
            if scheduled and dt.datetime.fromisoformat(scheduled)>dt.datetime.now(dt.timezone.utc):raise Conflict('scheduled publication time has not arrived')
            if current['state'] not in ('ready','retry') or current['next_attempt']>time.time() or current['attempts']>=self.max_attempts:
                raise Conflict('publication is in flight, uncertain, delayed or out of attempts; verify before retry')
            db.execute("UPDATE content_publications SET state='uploading',claim=?,attempts=attempts+1,updated=? WHERE id=?",(claim,time.time(),key))
            self._event(db,principal,key,'submission_started',{'attempt':current['attempts']+1})
        try:
            with self._operation(publisher,profile['platform'],'publication_submit'):
                receipt=publisher.submit(json.loads(item['payload']),profile,credential,key)
            if not receipt.remote_id:raise ValueError('provider did not return a verifiable remote identity')
        except Exception as exc:
            safe=isinstance(exc,DefinitelyNotSubmitted);state='retry' if safe and current['attempts']+1<self.max_attempts else 'failed' if safe else 'uncertain'
            with self.content.jobs.transaction() as db:
                db.execute('UPDATE content_publications SET state=?,error=?,next_attempt=?,updated=? WHERE id=? AND claim=?',
                    (state,'Provider confirmed no submission' if safe else 'Submission outcome is uncertain; do not resubmit',time.time()+min(3600,30*2**current['attempts']),time.time(),key,claim))
                self._event(db,principal,key,state,{'error_type':type(exc).__name__})
            return self.status(principal,key)
        with self.content.jobs.transaction() as db:
            db.execute("UPDATE content_publications SET state='processing',remote_id=?,error=NULL,updated=? WHERE id=? AND claim=?",(receipt.remote_id,time.time(),key,claim))
            self._event(db,principal,key,'upload_accepted',{'remote_id':receipt.remote_id,'published_verified':False})
        return self.status(principal,key)

    def reconcile(self,principal,key,*,evidence,remote_id=None,confirmed_not_submitted=False):
        """Resolve ambiguous outcomes without inventing publication success."""
        if not evidence or bool(remote_id)==bool(confirmed_not_submitted):raise ValueError('evidence and one explicit reconciliation outcome required')
        with self.content.jobs.transaction() as db:
            row=self._publication(db,principal,key)
            if row['state'] not in ('uploading','uncertain'):raise Conflict('only ambiguous submissions need reconciliation')
            state='processing' if remote_id else 'retry' if row['attempts']<self.max_attempts else 'failed'
            db.execute('UPDATE content_publications SET state=?,remote_id=?,next_attempt=0,error=NULL,updated=? WHERE id=?',(state,remote_id,time.time(),key))
            self._event(db,principal,key,'reconciled',{'actor':principal.subject,'evidence':evidence,'confirmed_not_submitted':bool(confirmed_not_submitted),'remote_id':remote_id})
        return self.status(principal,key)

    def record_manual(self,principal,key,*,remote_id,url,evidence):
        from compliance.provenance import public_url
        if not remote_id or not evidence or not public_url(url):raise ValueError('remote identity, public URL and manual evidence required')
        with self.content.jobs.connection() as db:
            row=self._publication(db,principal,key);item=self.content._item(db,principal,row['content'],'production:approve')
        self.content.check_source(principal,item)
        with self.content.jobs.transaction() as db:
            current=self._publication(db,principal,key)
            if current['state'] not in ('ready','reported_published') or item['status']!='approved' or item['fingerprint']!=current['fingerprint']:
                raise Conflict('current destination approval required')
            db.execute("UPDATE content_publications SET state='reported_published',remote_id=?,remote_url=?,updated=? WHERE id=?",(remote_id,public_url(url),time.time(),key))
            self._event(db,principal,key,'manual_report_unverified',{'actor':principal.subject,'evidence':evidence,'url':public_url(url)})
        return self.status(principal,key)

    def verify(self,principal,key):
        row,item,profile,publisher,credential=self._context(principal,key)
        if row['state']=='published':return self.status(principal,key)
        if not row['remote_id']:raise Conflict('unknown remote identity; reconcile provider idempotency record before any retry')
        with self._operation(publisher,profile['platform'],'publication_verify'):
            receipt=publisher.verify(row['remote_id'],profile,credential)
        if receipt.remote_id!=row['remote_id']:raise ValueError('publication verification identity mismatch')
        state='published' if receipt.state=='published' and receipt.verified is True else 'failed' if receipt.state=='failed' and receipt.verified else 'processing'
        from compliance.provenance import public_url
        with self.content.jobs.transaction() as db:
            current=self._publication(db,principal,key)
            if current['remote_id']!=receipt.remote_id:raise Conflict('remote identity changed during verification')
            db.execute('UPDATE content_publications SET state=?,remote_url=?,updated=? WHERE id=?',(state,public_url(receipt.url),time.time(),key))
            if state=='published':db.execute("UPDATE content_slots SET status='published' WHERE tenant=? AND channel=? AND content=? AND fingerprint=? AND status!='cancelled'",(principal.tenant_id,row['channel'],row['content'],row['fingerprint']))
            self._event(db,principal,key,'verified_'+state,{'verified':receipt.verified,'remote_id':receipt.remote_id})
        return self.status(principal,key)

    def status(self,principal,key):
        with self.content.jobs.connection() as db:
            row=self._publication(db,principal,key)
            events=[dict(r) for r in db.execute('SELECT created,kind,details FROM content_publication_events WHERE publication=? AND tenant=? ORDER BY id',(key,principal.tenant_id))]
        return {k:row[k] for k in ('id','content','channel','fingerprint','state','attempts','next_attempt','remote_id','remote_url','error')}|{'history':events,'published_verified':row['state']=='published'}

    def history(self,principal,workspace):
        with self.content.jobs.connection() as db:
            self.content.access.require(principal,workspace,'production:read',db)
            rows=db.execute('SELECT id,content,channel,state,remote_id,remote_url,created,updated FROM content_publications WHERE tenant=? AND workspace=? ORDER BY created DESC',(principal.tenant_id,workspace)).fetchall()
            return [dict(r) for r in rows]

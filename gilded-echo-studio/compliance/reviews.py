"""Private, scoped operator review receipts; customer script assertions are ignored."""
import datetime as dt
import json
import os
from pathlib import Path
import time

from compliance.provenance import atomic_json,digest
from compliance.registry import CONTEXTS


class Reviews:
    def __init__(self,root,clock=time.time):
        self.path=Path(root)/'.gilded_echo/compliance_reviews.json'
        self.clock=clock

    def events(self):
        if not self.path.exists():return []
        rows=json.loads(self.path.read_text())
        previous=None
        for row in rows:
            if row.get('previous')!=previous or row.get('hash')!=digest({k:v for k,v in row.items() if k!='hash'}):
                raise ValueError('compliance review chain is invalid')
            previous=row['hash']
        return rows

    def find(self,scope,fingerprint,context):
        rows=[r for r in self.events() if (r['scope'],r['fingerprint'],r['context'])==(scope,fingerprint,context)]
        row=rows[-1] if rows else None
        return row if row and not row['revoked'] and row['expires']>self.clock() else None

    def record(self,scope,fingerprint,context,*,actor,reason,evidence,expires,representation=None,revoked=False,review_kind='operator'):
        if context not in CONTEXTS or not actor or not reason or not evidence or not self.clock()<expires<=self.clock()+366*86400 or len(scope)>300:
            raise ValueError('scoped, evidence-backed, expiring review required')
        if review_kind not in ('operator','engineering_terms','legal') or review_kind=='engineering_terms' and (not scope.startswith('provider:') or context!='commercial_content'):
            raise ValueError('engineering terms assessments may only cover provider terms, never asset/output/human approval')
        root=self.path.parent.parent
        if root.stat().st_uid!=os.geteuid() or self.path.is_symlink() or self.path.parent.is_symlink():
            raise PermissionError('review recording requires the production owner and private regular files')
        import fcntl
        self.path.parent.mkdir(exist_ok=True,mode=0o700)
        with open(self.path.with_suffix('.lock'),'a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            rows=self.events()
            row={'scope':scope,'fingerprint':fingerprint,'context':context,'actor':actor,'reason':reason,
                 'evidence':evidence,'expires':expires,'representation':representation,'revoked':bool(revoked),
                 'review_kind':review_kind,
                 'recorded_at':dt.datetime.fromtimestamp(self.clock(),dt.timezone.utc).isoformat(),
                 'previous':rows[-1]['hash'] if rows else None}
            row['hash']=digest(row);rows.append(row)
            atomic_json(self.path,rows)
        return row['hash']


def provider_review(root,key,registry,context):
    """Reuse trusted local content-provider terms without sharing customer reviews.

    A production-specific review/revocation takes precedence. The shared store is
    only for provider terms in commercial_content, never SaaS/output/asset rights.
    """
    local=Reviews(root);scope='provider:'+key
    if any(r['scope']==scope and r['context']==context for r in local.events()):
        return local.find(scope,registry.fingerprint(key),context)
    if context!='commercial_content':return None
    from compliance.registry import ROOT
    shared=Path(os.environ.get('GILDED_ECHO_PROVIDER_REVIEW_ROOT') or ROOT/'output/compliance/provider-terms')
    book=Reviews(shared)
    if not book.path.is_file():return None
    if any(p.is_symlink() for p in (shared,book.path.parent,book.path)) or book.path.stat().st_uid!=os.geteuid():
        raise PermissionError('provider terms store must be owned private regular files')
    row=book.find(scope,registry.fingerprint(key),context)
    if row:
        bindings=[value.split(':',1)[1] for value in row['evidence'] if value.startswith('assessment-sha256:')]
        if bindings:
            files=[Path(value) for value in row['evidence'] if Path(value).is_absolute()]
            if len(bindings)!=1 or len(files)!=1 or not files[0].resolve().is_relative_to(shared.resolve()) or files[0].is_symlink():
                raise ValueError('Invalid provider terms evidence binding')
            if digest(json.loads(files[0].read_text()))!=bindings[0]:raise ValueError('Provider terms evidence changed; assessment is invalid')
    return row if row and row.get('review_kind')=='engineering_terms' else None

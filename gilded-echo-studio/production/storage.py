"""Tenant-scoped artifact catalog with checksums, atomic quota holds and retention.

Backends are private and accessed through the catalog/control authorization layer.
Local signing uses opaque HMAC tokens, never public filesystem URLs.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import sqlite3
import tempfile
import time
import uuid

from production.contracts import identifier, Conflict


def relative_key(key):
    if not isinstance(key,str) or not key or '\\' in key or '%' in key or '\x00' in key or key.startswith('/') or any(ord(char)<32 or ord(char)==127 for char in key):
        raise ValueError('invalid relative artifact key')
    parts=key.split('/')
    if any(p in ('','.','..') for p in parts) or len(key.encode())>1024:
        raise ValueError('unsafe artifact key')
    return PurePosixPath(*parts).as_posix()


def checksum(path):
    value=hashlib.sha256()
    with open(path,'rb') as handle:
        for chunk in iter(lambda:handle.read(1024*1024),b''):
            value.update(chunk)
    return value.hexdigest()


class LocalStorage:
    def __init__(self,root,signing_key=None):
        self.root=Path(root).resolve()
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        if signing_key is not None and len(signing_key)<32:
            raise ValueError('download signing keys require at least 32 bytes')
        self.signing_key=signing_key

    def _path(self,key):
        path=self.root/relative_key(key)
        if not path.resolve().is_relative_to(self.root):
            raise PermissionError('artifact escapes storage root')
        current=path
        while current!=self.root:
            if current.is_symlink():
                raise PermissionError('storage symlinks are not allowed')
            current=current.parent
        return path

    def put(self,key,source,metadata):
        target=self._path(key)
        target.parent.mkdir(parents=True,exist_ok=True)
        fd,part=tempfile.mkstemp(dir=target.parent,suffix='.part')
        try:
            with os.fdopen(fd,'wb') as out,open(source,'rb') as source_file:
                shutil.copyfileobj(source_file,out,1024*1024)
                out.flush()
                os.fsync(out.fileno())
            if checksum(part)!=metadata['sha256']:
                raise ValueError('source changed while uploading')
            os.replace(part,target)
        finally:
            Path(part).unlink(missing_ok=True)

    def get(self,key,destination):
        source=self._path(key)
        destination=Path(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        with source.open('rb') as src,destination.open('wb') as out:
            shutil.copyfileobj(src,out,1024*1024)

    def delete(self,key):
        self._path(key).unlink(missing_ok=True)

    def list_keys(self,prefix):
        root=self._path(prefix)
        if not root.exists():
            return []
        return [(p.relative_to(self.root).as_posix(),p.stat().st_mtime) for p in root.rglob('*')
                if p.is_file() and not p.is_symlink() and not p.name.endswith('.part')]

    def signed_get(self,key,expires=300):
        relative_key(key)
        if not self.signing_key:
            raise ValueError('persistent signing key required for download tokens')
        if not 1<=expires<=900:
            raise ValueError('download tokens expire within 15 minutes')
        payload=json.dumps({'key':key,'expires':int(time.time())+expires},sort_keys=True,separators=(',',':'))
        import base64
        encoded=base64.urlsafe_b64encode(payload.encode()).decode().rstrip('=')
        signature=hmac.new(self.signing_key,encoded.encode(),hashlib.sha256).hexdigest()
        return encoded+'.'+signature

    def verify_token(self,token):
        if not self.signing_key:
            raise PermissionError('signing key not configured')
        import base64
        try:
            encoded,signature=token.rsplit('.',1)
            expected=hmac.new(self.signing_key,encoded.encode(),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature,expected):
                raise ValueError('signature')
            payload=json.loads(base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4)))
            if payload['expires']<=time.time():
                raise ValueError('expired')
            return relative_key(payload['key'])
        except (ValueError,KeyError,TypeError):
            raise PermissionError('invalid or expired download token') from None


class S3Storage:
    """S3-compatible private storage; accepts an injected client for offline tests.

    Real network operations require a financial context. Credentials come from the
    SDK environment/workload identity, never the production configuration.
    """
    def __init__(self,bucket,client=None,endpoint_url=None):
        if endpoint_url:
            from urllib.parse import urlparse
            parsed=urlparse(endpoint_url)
            if parsed.scheme!='https' and parsed.hostname not in ('localhost','127.0.0.1','::1'):
                raise ValueError('remote object storage requires HTTPS')
        self.bucket=bucket
        self.requires_finance=client is None
        if client is None:
            import boto3
            from botocore.config import Config
            client=boto3.client('s3',endpoint_url=endpoint_url,config=Config(signature_version='s3v4',
                connect_timeout=10,read_timeout=60,retries={'total_max_attempts':1},s3={'addressing_style':'path'}))
        self.client=client

    @contextmanager
    def _operation(self,kind,units):
        from costs import runtime
        if self.requires_finance and not runtime.active():
            raise PermissionError('S3 requests require an admitted financial context')
        with runtime.operation('object-storage',kind,units,billing='external'):
            yield

    def put(self,key,source,metadata):
        key=relative_key(key)
        size=Path(source).stat().st_size
        if size>5_000_000_000:
            raise ValueError('single artifact exceeds PUT size limit; split into checkpoint segments')
        with self._operation('storage_put',{'api_requests':1,'upload_bytes':size}):
            with open(source,'rb') as body:
                self.client.put_object(Bucket=self.bucket,Key=key,Body=body,ContentLength=size,
                    Metadata={'sha256':metadata['sha256']},ContentType=metadata.get('content_type','application/octet-stream'))
        with self._operation('storage_head',{'api_requests':1}):
            head=self.client.head_object(Bucket=self.bucket,Key=key)
        if head['ContentLength']!=size or head.get('Metadata',{}).get('sha256')!=metadata['sha256']:
            raise ValueError('uploaded object failed metadata verification')

    def get(self,key,destination):
        key=relative_key(key)
        with self._operation('storage_head',{'api_requests':1}):
            head=self.client.head_object(Bucket=self.bucket,Key=key)
        size=head['ContentLength']
        with self._operation('storage_get',{'api_requests':1,'download_bytes':size}):
            response=self.client.get_object(Bucket=self.bucket,Key=key)
            try:
                with open(destination,'wb') as out:
                    read=0
                    while True:
                        chunk=response['Body'].read(min(1024*1024,max(1,size-read+1)))
                        if not chunk:
                            break
                        read+=len(chunk)
                        if read>size:
                            raise ValueError('object size changed during transfer')
                        out.write(chunk)
                if read!=size:
                    raise ValueError('object download incomplete')
            finally:
                response['Body'].close()

    def delete(self,key):
        with self._operation('storage_delete',{'api_requests':1}):
            self.client.delete_object(Bucket=self.bucket,Key=relative_key(key))

    def list_keys(self,prefix):
        key=relative_key(prefix)+'/'
        token=None
        while True:
            params={'Bucket':self.bucket,'Prefix':key,'MaxKeys':1000}
            if token:
                params['ContinuationToken']=token
            with self._operation('storage_list',{'api_requests':1}):
                page=self.client.list_objects_v2(**params)
            for item in page.get('Contents',[]):
                yield item['Key'],item['LastModified'].timestamp()
            if not page.get('IsTruncated'):
                return
            token=page['NextContinuationToken']

    def signed_get(self,key,expires=300):
        if not 1<=expires<=900:
            raise ValueError('download URLs expire within 15 minutes')
        return self.client.generate_presigned_url('get_object',Params={'Bucket':self.bucket,'Key':relative_key(key)},ExpiresIn=expires)


class ArtifactStore:
    def __init__(self,path,backend,default_quota_bytes=20_000_000_000):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.backend=backend
        self.default_quota_bytes=default_quota_bytes
        with self.transaction() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,production TEXT NOT NULL,
              name TEXT NOT NULL,object_key TEXT NOT NULL,sha256 TEXT NOT NULL,bytes INTEGER NOT NULL,
              created REAL NOT NULL,expires REAL NOT NULL,kind TEXT NOT NULL,metadata TEXT NOT NULL,status TEXT NOT NULL,
              UNIQUE(tenant,production,name));
            CREATE TABLE IF NOT EXISTS quotas(tenant TEXT PRIMARY KEY,bytes INTEGER NOT NULL);
            ''')
        os.chmod(self.path,0o600)

    @contextmanager
    def transaction(self):
        db=sqlite3.connect(self.path,timeout=30,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def put(self,tenant,production,name,source,*,kind='artifact',retention_days=30,metadata=None):
        identifier(tenant);identifier(production);relative_key(name)
        if not 1<=retention_days<=3650:
            raise ValueError('retention must be one to 3650 days')
        source=Path(source)
        if source.is_symlink() or not source.is_file():
            raise ValueError('artifacts must be regular non-symlink files')
        sha,size=checksum(source),source.stat().st_size
        key=f'tenants/{tenant}/productions/{production}/objects/{sha}'
        artifact=uuid.uuid4().hex
        previous=None
        with self.transaction() as db:
            previous=db.execute('SELECT * FROM artifacts WHERE tenant=? AND production=? AND name=?',(tenant,production,name)).fetchone()
            if previous and previous['status']=='uploading':
                raise Conflict('artifact upload already in progress')
            if previous and previous['sha256']==sha and previous['status']=='ready' and previous['expires']>time.time():
                updated=dict(metadata or {},mtime_ns=source.stat().st_mtime_ns)
                db.execute('UPDATE artifacts SET metadata=?,kind=? WHERE id=?',(json.dumps(updated),kind,previous['id']))
                result=dict(previous)
                result['metadata']=updated
                result['kind']=kind
                return result
            quota=db.execute('SELECT bytes FROM quotas WHERE tenant=?',(tenant,)).fetchone()
            limit=quota[0] if quota else self.default_quota_bytes
            used=db.execute("SELECT coalesce(sum(bytes),0) FROM artifacts WHERE tenant=? AND status IN ('ready','uploading','uncertain')",(tenant,)).fetchone()[0]
            if used+size>limit:
                raise PermissionError('tenant storage quota exceeded, including in-flight uploads')
            if previous:
                db.execute('UPDATE artifacts SET name=? WHERE id=?',('.replaced/'+previous['id'],previous['id']))
            db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (artifact,tenant,production,name,key,sha,size,time.time(),time.time()+retention_days*86400,kind,
                 json.dumps(dict(metadata or {},mtime_ns=source.stat().st_mtime_ns)),'uploading'))
        try:
            self.backend.put(key,source,{'sha256':sha})
            with self.transaction() as db:
                db.execute("UPDATE artifacts SET status='ready' WHERE id=?",(artifact,))
                if previous:
                    db.execute('DELETE FROM artifacts WHERE id=?',(previous['id'],))
        except BaseException:
            with self.transaction() as db:
                # A transport/HEAD failure may follow a successful remote upload.
                # Retain the quota hold until an operator reconciles the object.
                db.execute("UPDATE artifacts SET status='uncertain',name=? WHERE id=?",('.uncertain/'+artifact,artifact))
                if previous:
                    db.execute('UPDATE artifacts SET name=? WHERE id=?',(name,previous['id']))
            raise
        return self.get(artifact,tenant,production)

    def get(self,artifact,tenant,production=None):
        with self.transaction() as db:
            row=db.execute("SELECT * FROM artifacts WHERE id=? AND tenant=? AND status='ready'"+(' AND production=?' if production else ''),
                           (artifact,tenant,production) if production else (artifact,tenant)).fetchone()
            if row is None or row['expires']<=time.time():
                raise KeyError('artifact not found or expired')
            result=dict(row)
            result['metadata']=json.loads(result['metadata'])
            return result

    def list(self,tenant,production):
        with self.transaction() as db:
            ids=[row[0] for row in db.execute("SELECT id FROM artifacts WHERE tenant=? AND production=? AND status='ready' AND expires>? ORDER BY name",(tenant,production,time.time()))]
        return [self.get(key,tenant,production) for key in ids]

    def materialize(self,artifact,tenant,production,destination):
        record=self.get(artifact,tenant,production)
        destination=Path(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        fd,temporary=tempfile.mkstemp(dir=destination.parent,suffix='.part')
        os.close(fd)
        try:
            self.backend.get(record['object_key'],temporary)
            if Path(temporary).stat().st_size!=record['bytes'] or checksum(temporary)!=record['sha256']:
                raise ValueError('artifact checksum mismatch')
            os.replace(temporary,destination)
            mtime=record['metadata'].get('mtime_ns')
            if mtime:
                os.utime(destination,ns=(mtime,mtime))
        finally:
            Path(temporary).unlink(missing_ok=True)
        return destination

    def signed_get(self,artifact,tenant,production,expires=300):
        row=self.get(artifact,tenant,production)
        remaining=int(row['expires']-time.time())
        return self.backend.signed_get(row['object_key'],min(expires,remaining))

    def purge_expired(self,tenant,now=None):
        # Quota reclamation happens only after object deletion succeeds. References
        # to a shared checksum in the same production prevent premature deletion.
        now=time.time() if now is None else now
        removed=[]
        with self.transaction() as db:
            expired=db.execute("SELECT * FROM artifacts WHERE tenant=? AND expires<=? AND status='ready'",(tenant,now)).fetchall()
            for row in expired:
                live=db.execute("SELECT count(*) FROM artifacts WHERE object_key=? AND expires>?",(row['object_key'],now)).fetchone()[0]
                if not live:
                    self.backend.delete(row['object_key'])
                db.execute('DELETE FROM artifacts WHERE id=?',(row['id'],))
                removed.append(row['id'])
        return removed

    def set_quota(self,tenant,bytes_limit):
        identifier(tenant)
        if bytes_limit<0:
            raise ValueError('quota cannot be negative')
        with self.transaction() as db:
            db.execute('INSERT OR REPLACE INTO quotas VALUES(?,?)',(tenant,bytes_limit))

    def reconcile_uncertain_upload(self,artifact,tenant,*,actor,reason):
        """Operator-confirmed cleanup; retain quota on any delete failure."""
        if not actor or not reason or self.path.stat().st_uid!=os.geteuid():
            raise PermissionError('storage reconciliation requires the database owner, actor and reason')
        with self.transaction() as db:
            row=db.execute("SELECT * FROM artifacts WHERE id=? AND tenant=? AND status='uncertain'",(artifact,tenant)).fetchone()
            if not row:
                raise KeyError('uncertain upload not found')
            other=db.execute('SELECT count(*) FROM artifacts WHERE object_key=? AND id!=?',(row['object_key'],artifact)).fetchone()[0]
            if not other:
                self.backend.delete(row['object_key'])
            db.execute('DELETE FROM artifacts WHERE id=?',(artifact,))
            db.execute('CREATE TABLE IF NOT EXISTS storage_audit(created REAL,tenant TEXT,actor TEXT,action TEXT,details TEXT)')
            db.execute('INSERT INTO storage_audit VALUES(?,?,?,?,?)',(time.time(),tenant,actor,'uncertain_upload_deleted',json.dumps({'artifact':artifact,'reason':reason})))

    def garbage_collect(self,tenant,production,min_age_seconds=3600):
        identifier(tenant);identifier(production)
        prefix=f'tenants/{tenant}/productions/{production}/objects'
        with self.transaction() as db:
            references={r[0] for r in db.execute('SELECT object_key FROM artifacts WHERE tenant=? AND production=?',(tenant,production))}
            removed=[]
            for key,modified in self.backend.list_keys(prefix):
                if key not in references and modified<=time.time()-min_age_seconds:
                    self.backend.delete(key)
                    removed.append(key)
            return removed

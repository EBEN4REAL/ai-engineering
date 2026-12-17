"""Capture actual retrieval evidence. Missing legacy evidence stays missing."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import tempfile
import functools
from urllib.parse import urlsplit,urlunsplit

from compliance.registry import provider_id


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def checksum(path):
    result=hashlib.sha256()
    with open(path,'rb') as file:
        for chunk in iter(lambda:file.read(1024*1024),b''):
            result.update(chunk)
    return result.hexdigest()


def atomic_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(dir=path.parent,prefix=path.name+'.',suffix='.part')
    try:
        with os.fdopen(fd,'w') as out:
            json.dump(value,out,indent=2,ensure_ascii=False,allow_nan=False)
            out.flush();os.fsync(out.fileno())
        os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)


def public_url(value):
    if not value:return None
    try:
        parsed=urlsplit(str(value))
        if parsed.scheme not in ('http','https') or not parsed.hostname:return None
        host=parsed.hostname
        if ':' in host:host='['+host+']'
        if parsed.port:host+=':'+str(parsed.port)
        # Signed query strings and URL userinfo never become customer reports.
        return urlunsplit((parsed.scheme,host,parsed.path,'',''))
    except ValueError:
        return None


def sidecar(path):
    return Path(str(path)+'.provenance.json')


def derived(path,source,operation):
    """A local derivative receipt is creation evidence, never a new rights grant."""
    row={'schema_version':1,'asset_sha256':checksum(path),'source_sha256':checksum(source),
        'created_at':dt.datetime.now(dt.timezone.utc).isoformat(),'creation_method':operation,
        'commercial_approval_status':'pending_review'}
    atomic_json(sidecar(path),row)
    return row


def retrieved(path,url,*,source_sha256=None):
    path=Path(path)
    row={'schema_version':1,'retrieved_at':dt.datetime.now(dt.timezone.utc).isoformat(),
         'download_url':public_url(url),'source_sha256':source_sha256 or checksum(path),
         'downloaded_file_sha256':checksum(path)}
    atomic_json(sidecar(path),row)
    return row


def download_evidence(path):
    try:
        row=json.loads(sidecar(path).read_text())
        if row['downloaded_file_sha256']==checksum(path):return row
    except (OSError,ValueError,KeyError):pass
    return {'retrieved_at':None,'source_sha256':None,'download_url':None,
            'legacy_evidence_gap':'No checksum-matching retrieval receipt. File mtime is not a retrieval date.'}


def attach(asset,path,*,source_path=None,changes=()):
    path=Path(path)
    prior=asset.get('provenance') or {}
    evidence=download_evidence(source_path or path)
    if prior.get('source_sha256'):
        evidence={key:prior.get(key) for key in ('retrieved_at','source_sha256','download_url','legacy_evidence_gap')}
    original=asset.get('provider')=='Graphic' or (asset.get('provider')=='Original' and asset.get('license')=='original')
    row={'schema_version':1,'provider_id':provider_id(asset.get('provider','unknown')),
         'source_url':public_url(asset.get('source') or asset.get('original_url')),
         'creator':asset.get('artist') or None,'license':asset.get('license') or 'UNKNOWN',
         'license_url':public_url(asset.get('license_url')),'credit':asset.get('credit') or '',
         **evidence,'asset_sha256':checksum(path),'commercial_approval_status':'pending_review',
         'representation':asset.get('representation',prior.get('representation','programmatic' if original else 'unknown')),
         'synthetic':bool(asset.get('is_ai_generated') or prior.get('synthetic')),
         'modifications':list(dict.fromkeys([*prior.get('modifications',[]),*changes])),
         'rights_metadata':asset.get('rights_metadata',prior.get('rights_metadata',{})),
         'components':prior.get('components',[])}
    if original:
        row.update(retrieved_at=None,source_sha256=None,download_url=None,source_url=None,license='original',license_url=None,
                   creator='Gilded Echo programmatic composition',creation_method='programmatic original; imported components retain their own rights')
        row.pop('legacy_evidence_gap',None)
    asset['provenance']=row
    return row


def review_fingerprint(record):
    return digest({key:record.get(key) for key in ('provider_id','source_url','creator','license','license_url',
        'asset_sha256','source_sha256','rights_metadata','synthetic','components','production_usage',
        'production_context_sha256','modifications')})


def runtime_use(kind,name,**facts):
    root=os.environ.get('GILDED_ECHO_RUN_DIR')
    if not root:return
    path=Path(root)/'.gilded_echo/runtime_licenses.json'
    import fcntl
    path.parent.mkdir(parents=True,exist_ok=True)
    with open(path.with_suffix('.lock'),'a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        try:rows=json.loads(path.read_text())
        except FileNotFoundError:rows=[]
        row={'kind':kind,'name':name,**facts}
        if row not in rows:
            rows.append(row);atomic_json(path,rows)


def cache_model_receipt(path,model,revision):
    """Bind a newly generated response to the model identity observed at inference."""
    atomic_json(Path(str(path)+'.model-receipt'),
                {'model':model,'response_sha256':checksum(path),'revision':revision})


def cached_model_revision(path,model):
    """Legacy caches remain usable, but today's tag cannot identify their producer."""
    try:
        row=json.loads(Path(str(path)+'.model-receipt').read_text())
        if row.get('model')==model and row.get('response_sha256')==checksum(path):
            return row.get('revision')
    except (OSError,ValueError,AttributeError):pass
    return None


def voice_cache_receipt(wav,voice):
    """Call only after new synthesis; never attach current identities to legacy audio."""
    return {'voice':voice,'audio_sha256':checksum(wav),'model_revision':model_revision('kokoro'),
            'voice_revision':voice_revision(voice)}


def cached_voice_revisions(meta,wav,voice):
    try:
        row=json.loads(Path(meta).read_text()).get('compliance_provenance',{})
        if row.get('voice')==voice and row.get('audio_sha256')==checksum(wav):
            return row.get('model_revision'),row.get('voice_revision')
    except (OSError,ValueError,AttributeError):pass
    return None,None


def register_asset(root,path,*,provider,source_url,creator,license,license_url,evidence_file):
    """Record an explicit local intake, not an invented historical download date."""
    root=Path(root);path=Path(path);evidence_file=Path(evidence_file)
    if root.stat().st_uid!=os.geteuid() or path.is_symlink() or not path.is_file() or evidence_file.is_symlink() or not evidence_file.is_file():
        raise PermissionError('local owner and regular asset/evidence files required')
    if not creator or not license:raise ValueError('creator/rights holder and explicit licence required')
    target=root/'.gilded_echo/asset_rights.json'
    if target.is_symlink() or target.parent.is_symlink():raise PermissionError('private rights files cannot be symlinks')
    row={'provider_id':provider_id(provider),'source_url':public_url(source_url),'creator':creator,'license':license,
        'license_url':public_url(license_url),'asset_sha256':checksum(path),'source_sha256':checksum(path),
        'retrieved_at':dt.datetime.now(dt.timezone.utc).isoformat(),'retrieval_method':'explicit local intake',
        'original_remote_retrieval_date':None,'source_checksum_basis':'bytes of the explicitly imported file, not a claimed remote original',
        'rights_metadata':{'permission_evidence_sha256':checksum(evidence_file)},'commercial_approval_status':'pending_review'}
    import fcntl
    target.parent.mkdir(exist_ok=True,mode=0o700)
    with open(target.with_suffix('.lock'),'a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        try:rows=json.loads(target.read_text())
        except FileNotFoundError:rows={}
        rows[row['asset_sha256']]=row;atomic_json(target,rows)
    return row


def model_revision(name,*,host=None):
    """Read local immutable-cache identity only; never download weights for auditing."""
    if name=='kokoro':
        try:
            from huggingface_hub import try_to_load_from_cache
            cached=try_to_load_from_cache('hexgrad/Kokoro-82M','kokoro-v1_0.pth')
            if isinstance(cached,str):return Path(cached).parent.name
        except (ImportError,OSError,ValueError):pass
        return None
    # A local manifest says nothing about a model served by a remote Ollama host.
    if host and urlsplit(host).hostname not in ('localhost','127.0.0.1','::1'):return None
    if '/' in name or name.count(':')>1:return None
    model,_,tag=name.partition(':')
    if not model or not all(c.isalnum() or c in '_-.' for c in model+tag):return None
    path=Path(os.environ.get('OLLAMA_MODELS') or Path.home()/'.ollama/models')/'manifests/registry.ollama.ai/library'/model/(tag or 'latest')
    return checksum(path) if path.is_file() else None


@functools.lru_cache(maxsize=64)
def _cached_checksum(path,mtime,size):return checksum(path)


def voice_revision(voice):
    try:
        from huggingface_hub import try_to_load_from_cache
        cached=try_to_load_from_cache('hexgrad/Kokoro-82M','voices/'+voice+'.pt')
        if isinstance(cached,str):
            path=Path(cached);stat=path.stat()
            return _cached_checksum(str(path),stat.st_mtime_ns,stat.st_size)
    except (ImportError,OSError,ValueError):pass
    return None

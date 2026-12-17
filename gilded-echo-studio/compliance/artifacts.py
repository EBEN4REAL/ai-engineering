"""Check explicitly reviewed local model identities without downloading/loading them."""
import functools
import hashlib
from pathlib import Path
from urllib.parse import urlsplit


@functools.lru_cache(maxsize=16)
def _sha(path,size,modified):
    value=hashlib.sha256()
    with open(path,'rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):value.update(chunk)
    return value.hexdigest()


def issues(row):
    problems=[]
    for artifact in row.get('execution_artifacts',[]):
        if artifact['kind']=='huggingface':
            from huggingface_hub import try_to_load_from_cache
            file=try_to_load_from_cache(artifact['repo_id'],artifact['filename'])
            if not isinstance(file,str):
                problems.append('Reviewed local model/voice file is not cached; no automatic download is permitted')
                continue
            path=Path(file);stat=path.stat()
            if stat.st_size!=artifact['bytes'] or _sha(str(path.resolve()),stat.st_size,stat.st_mtime_ns)!=artifact['sha256']:
                problems.append('Local model/voice checksum differs from the reviewed artifact')
        elif artifact['kind']=='ollama':
            import requests,settings
            host=settings.get().ollama_host
            if urlsplit(host).hostname not in ('localhost','127.0.0.1','::1'):
                problems.append('This terms assessment covers local inference only; the configured remote provider requires its own review')
                continue
            response=requests.get(host.rstrip('/')+'/api/tags',timeout=5);response.raise_for_status()
            current=next((m.get('digest') for m in response.json()['models'] if m['name']==artifact['model']),None)
            if current!=artifact['manifest_digest']:
                problems.append('Installed model manifest differs from the reviewed local model')
        else:raise ValueError('Unsupported reviewed artifact kind')
    return problems

"""Reproducible local observations; no inference, provider signups or paid APIs."""
import datetime as dt
import json
import platform
from pathlib import Path
import subprocess
import urllib.request

from compliance.provenance import atomic_json,checksum,public_url
from compliance.registry import ROOT,Registry,provider_id
from compliance.runtime import ffmpeg_identity


def local_inventory(output):
    registry=Registry()
    assets=[]
    for path in sorted((ROOT/'assets').rglob('*')):
        if path.is_file() and not path.is_symlink() and path.suffix.lower() in ('.mp3','.wav','.jpg','.jpeg','.png','.mp4'):
            assets.append({'file':path.relative_to(ROOT).as_posix(),'sha256':checksum(path),'bytes':path.stat().st_size,
                'source_url':None,'creator':None,'license':'UNKNOWN','commercial_approval_status':'pending_review',
                'note':'No associated rights receipt inspected by this local-file inventory; do not infer rights from filename.'})
    research=[];scripts=[]
    for path in sorted((ROOT/'scripts').glob('*.json')):
        script=json.loads(path.read_text())
        scripts.append({'file':path.relative_to(ROOT).as_posix(),'sha256':checksum(path),'voice':script.get('voice'),
            'procedural_score':bool(script.get('score')),'imported_music':script.get('music',[]),
            'research_claim_count':len(script.get('research',[]))})
        for i,claim in enumerate(script.get('research',[]),1):
            for source in claim.get('sources',[]):
                if isinstance(source,dict):research.append({'script':path.name,'claim':i,'name':source.get('name'),
                    'url':public_url(source.get('url')),'author_claimed_status':claim.get('status'),
                    'citation_content_independently_verified':False,'reuse_terms_status':'pending per-source review'})
    models=[]
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags',timeout=5) as response:tags=json.load(response)['models']
        for tag in tags:
            request=urllib.request.Request('http://127.0.0.1:11434/api/show',data=json.dumps({'model':tag['name']}).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(request,timeout=5) as response:data=json.load(response)
            license=data.get('license','')
            import hashlib
            key=provider_id(tag['name'])
            models.append({'tag':tag['name'],'digest':tag['digest'],'provider_id':key,
                'locally_embedded_license_header':license.strip().splitlines()[:3],
                'locally_embedded_license_sha256':hashlib.sha256(license.encode()).hexdigest(),
                'registry_status':registry.get(key)['approval_status'],
                'upstream_terms_url':registry.get(key)['terms_url'],
                'conflict':'Local tag Apache text conflicts with inspected upstream research-only LICENSE' if key=='qwen25vl-3b' else None})
        model_status='Read-only local Ollama metadata; no model inference performed'
    except (OSError,KeyError,ValueError):model_status='Local Ollama metadata unavailable; model inventory incomplete'
    import settings
    binary=Path(settings.get().ffmpeg)
    try:
        stat=binary.stat()
        ffmpeg=ffmpeg_identity(str(binary),stat.st_mtime_ns,stat.st_size)
    except (OSError,subprocess.SubprocessError):ffmpeg={'status':'unavailable; build licensing not verified'}
    optional=[]
    tool=ROOT/'tools/ACE-Step-1.5'
    if (tool/'LICENSE').is_file():
        revision=None
        if (tool/'.git').exists():
            revision=subprocess.run(['git','-C',str(tool),'rev-parse','HEAD'],capture_output=True,text=True,timeout=10).stdout.strip()
        optional.append({'name':'ACE-Step-1.5','path':'tools/ACE-Step-1.5','revision':revision,'license_sha256':checksum(tool/'LICENSE'),
            'active_engine_score_backend':False,'environment_dependencies_and_all_weights_audited':False})
    datasets=[{'file':p.relative_to(ROOT).as_posix(),'sha256':checksum(p),'bytes':p.stat().st_size,
        'commercial_approval_status':'pending_review','note':'Dataset source/transformations require evidence; no historical retrieval date is inferred.'}
        for p in sorted((ROOT/'data/series').glob('*.csv'))]
    report={'schema_version':1,'observed_at':dt.datetime.now(dt.timezone.utc).isoformat(),'machine_os':platform.system(),
        'os_version':platform.mac_ver()[0] if platform.system()=='Darwin' else platform.release(),
        'registry_version':registry.data['version'],'registry_sha256':registry.digest,'legal_clearance':False,
        'local_media':assets,'chart_datasets':datasets,'scripts':scripts,'research_references':research,'local_models':models,'model_inventory_status':model_status,
        'ffmpeg':ffmpeg,'optional_tools':optional,
        'limitations':['No research citation/fact truth or per-publisher reuse right is inferred from the supplied URL.',
            'Local media filenames do not establish stock/library origin or customer sublicensing.',
            'Runtime package SBOM, system components, model weights, voice consent and service agreements are separate reviews.']}
    atomic_json(output,report)
    return {'report':str(output),'local_media':len(assets),'chart_datasets':len(datasets),'research_references':len(research),'local_models':len(models),'legal_clearance':False}

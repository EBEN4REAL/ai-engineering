"""Chart inputs retain their own rights and data lineage, separate from graphics."""
import json
from pathlib import Path
import re

from compliance.provenance import checksum,download_evidence,sidecar
from compliance.registry import ROOT

DATA_ROOT=ROOT/'data/series'


def records(script,production_id):
    uses={}
    for index,beat in enumerate(b for c in script.get('chapters',[]) for b in c.get('beats',[])):
        graphic=(beat.get('visual') or {}).get('graphic') or {}
        name=graphic.get('series')
        if name:
            if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',name):
                raise ValueError('invalid chart dataset identifier')
            uses.setdefault(name,[]).append({'production_id':production_id,'output':'documentary','beat':index+1,
                'selection':{k:graphic[k] for k in ('from','to','rebase','unit') if k in graphic}})
    result=[]
    for name,usage in sorted(uses.items()):
        path=DATA_ROOT/(name+'.csv')
        evidence=download_evidence(path) if path.is_file() else {}
        # Filename and adjacent metadata alone cannot establish legacy remote history.
        metadata={}
        if evidence.get('downloaded_file_sha256'):
            metadata=json.loads(sidecar(path).read_text()).get('dataset',{})
        result.append({'asset_id':'dataset:'+name,'title':name,'kind':'dataset','provider_id':metadata.get('provider_id','research-data-imports'),
            'creator':metadata.get('creator'),'license':metadata.get('license','UNKNOWN'),'license_url':metadata.get('license_url'),
            'source_url':metadata.get('source_url'),'credit':metadata.get('credit',''),'rights_metadata':metadata.get('rights_metadata',{}),
            'asset_sha256':checksum(path) if path.is_file() else None,'retrieved_at':evidence.get('retrieved_at'),
            'source_sha256':evidence.get('source_sha256'),'representation':'not_applicable','synthetic':False,
            'commercial_approval_status':'pending_review','production_usage':usage,
            'modifications':['monthly date/value CSV extraction; chart selection/rebasing as configured'],
            'evidence_gap':None if metadata else 'Bundled chart data lacks a checksum-matching source receipt; verify its original source and transformations.'})
    return result

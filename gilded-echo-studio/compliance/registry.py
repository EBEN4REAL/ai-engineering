import datetime as dt
import hashlib
import json
import os
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]
CLASSIFICATIONS={'approved','restricted','pending_review','prohibited'}
CONTEXTS={'personal','commercial_content','commercial_saas','redistribution','customer_sublicensing','automated_retrieval','modification'}
PERMISSIONS={'permitted','conditional','unknown','prohibited','not_applicable'}


class ComplianceStop(RuntimeError):
    pass


class Registry:
    def __init__(self,path=None):
        self.path=Path(path or os.environ.get('GILDED_ECHO_PROVIDER_REGISTRY') or ROOT/'config/provider_compliance.v1.json')
        raw=self.path.read_bytes()
        self.data=json.loads(raw)
        self.digest=hashlib.sha256(raw).hexdigest()
        if self.data.get('schema_version')!=1 or not self.data.get('version') or not isinstance(self.data.get('providers'),dict):
            raise ValueError('versioned provider registry required')
        required={'name','source_url','license','terms_url','verification_date','approval_status','permissions',
                  'attribution_requirements','usage_restrictions','rate_limits','legal_uncertainties','evidence'}
        for key,row in self.data['providers'].items():
            if required-set(row) or row['approval_status'] not in CLASSIFICATIONS or set(row['permissions'])!=CONTEXTS:
                raise ValueError('incomplete provider classification: '+key)
            if not set(row['permissions'].values())<=PERMISSIONS:
                raise ValueError('unknown provider permission')
            if row['verification_date']:
                dt.date.fromisoformat(row['verification_date'])
            if row['approval_status']=='approved' and (not row['verification_date'] or not row['evidence']):
                raise ValueError('approved providers require dated authoritative evidence')

    def get(self,key):
        return self.data['providers'].get(key,{'name':key,'source_url':None,'license':'UNKNOWN','terms_url':None,
            'verification_date':None,'approval_status':'pending_review','permissions':dict.fromkeys(CONTEXTS,'unknown'),
            'attribution_requirements':'Unknown','usage_restrictions':[],'rate_limits':{},
            'legal_uncertainties':['Unregistered provider; no commercial authorization established.'],'evidence':[]})

    def fingerprint(self,key):
        return hashlib.sha256(json.dumps(self.get(key),sort_keys=True).encode()).hexdigest()

    def issues(self,key,context='commercial_saas',reviewed=False):
        row=self.get(key)
        permission=row['permissions'][context]
        if row['approval_status']=='prohibited' or permission=='prohibited':
            return [f'{key}: prohibited for {context} by the configured policy; obtain an alternative licence and update trusted registry first']
        if row['approval_status']=='pending_review' or permission=='unknown':
            return [f'{key}: terms/rights remain pending review for {context}']
        if (row['approval_status']=='restricted' or permission=='conditional') and not reviewed:
            return [f'{key}: documented conditions require a scoped operator/legal review']
        return []


def provider_id(name):
    return {'Wikimedia':'wikimedia','Openverse':'openverse','Pixabay':'pixabay','Graphic':'programmatic',
            'Original':'programmatic','qwen3:8b':'qwen3-8b','gemma3:4b':'gemma3-4b',
            'qwen2.5vl:3b':'qwen25vl-3b','qwen2.5vl:7b':'qwen25vl-7b','kokoro':'kokoro-82m'}.get(name,name)


def check_model(name):
    """Block explicitly noncommercial/unknown models before commercial inference.

    Conditional terms are retained for publication review, not falsely approved.
    A model's SDK licence is never used as its weight licence.
    """
    if os.environ.get('GILDED_ECHO_COMPLIANCE_CONTEXT') not in ('commercial_content','commercial_saas'):
        return
    key=provider_id(name)
    row=Registry().get(key)
    context=os.environ['GILDED_ECHO_COMPLIANCE_CONTEXT']
    if row['permissions'][context] in ('unknown','prohibited') or row['approval_status'] in ('pending_review','prohibited'):
        raise ComplianceStop(f'{key}: commercial model use is not authorized by the provider registry')
    if row['approval_status']=='restricted' or row['permissions'][context]=='conditional':
        from compliance.reviews import provider_review
        registry=Registry()
        if not os.environ.get('GILDED_ECHO_RUN_DIR') or not provider_review(os.environ['GILDED_ECHO_RUN_DIR'],key,registry,context):
            raise ComplianceStop(f'{key}: record the applicable scoped provider terms review before commercial inference')
    from compliance.artifacts import issues
    problems=issues(row)
    if problems:raise ComplianceStop(key+': '+'; '.join(problems))


def check_retrieval(name):
    context=os.environ.get('GILDED_ECHO_COMPLIANCE_CONTEXT')
    if context not in ('commercial_content','commercial_saas'):return
    check_model(name)
    row=Registry().get(provider_id(name))
    if row['permissions']['automated_retrieval'] in ('unknown','prohibited'):
        raise ComplianceStop(f'{name}: automated retrieval terms are not authorized')

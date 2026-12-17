"""Vendor-neutral job, identity, stage and worker contracts. No renderer imports."""
from dataclasses import dataclass, field
from enum import Enum
import json
import re
from typing import Protocol, Any


class State(str, Enum):
    PENDING='pending'
    QUEUED='queued'
    RUNNING='running'
    PAUSED='paused'
    AWAITING_APPROVAL='awaiting_approval'
    COMPLETED='completed'
    FAILED='failed'
    CANCELLED='cancelled'


class AuthorizationError(PermissionError):
    pass


class Conflict(RuntimeError):
    pass


class NeedsApproval(RuntimeError):
    pass


class RetryableError(RuntimeError):
    """A provider explicitly confirms retry safety; ambiguous paid calls never use this."""


class StopRequested(RuntimeError):
    def __init__(self,state):
        self.state=State(state)
        super().__init__(self.state.value)


def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',value):
        raise ValueError('invalid identifier')
    return value


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    subject: str
    scopes: frozenset[str]

    def __post_init__(self):
        identifier(self.tenant_id)
        if not isinstance(self.subject, str) or not 1 <= len(self.subject) <= 200:
            raise ValueError('bounded trusted identity subject required')

    def require(self,scope,tenant=None):
        if tenant is not None and tenant!=self.tenant_id:
            raise AuthorizationError('resource not found or access denied')
        if scope not in self.scopes and 'admin' not in self.scopes:
            raise AuthorizationError('permission denied')


class Authenticator(Protocol):
    def authenticate(self,token: str) -> Principal: ...


class SubscriptionAuthorizer(Protocol):
    def authorize(self,principal: Principal,budget_usd: str,stages: list[str]) -> None: ...


@dataclass(frozen=True)
class StageSpec:
    name: str
    provider: str='studio'
    resource: str='cpu'
    max_attempts: int=2
    timeout_seconds: int=7200
    approval_before: bool=False
    options: dict=field(default_factory=dict)

    def __post_init__(self):
        identifier(self.name)
        identifier(self.provider)
        if self.resource not in ('cpu','gpu','hosted') or not 1<=self.max_attempts<=5 or not 1<=self.timeout_seconds<=86400:
            raise ValueError('invalid bounded stage requirements')


@dataclass(frozen=True)
class ProductionRequest:
    project_id: str
    script: dict
    stages: list[StageSpec]
    environment: str='local'
    profile: str='balanced'
    budget_usd: str='1.00'
    retention_days: int=30
    final_approval_required: bool=True
    reserved_output_seconds: int|None=None
    premium_credits: int=0

    def __post_init__(self):
        if self.reserved_output_seconds is not None and (type(self.reserved_output_seconds) is not int or not 1 <= self.reserved_output_seconds <= 1_000_000):
            raise ValueError('bounded integer output reservation required')
        if type(self.premium_credits) is not int or not 0 <= self.premium_credits <= 1_000_000:
            raise ValueError('bounded integer premium reservation required')


@dataclass
class StageContext:
    job_id: str
    tenant_id: str
    workspace: Any
    production_root: Any
    script_path: Any
    stage: StageSpec
    environment: dict
    check_control: Any
    progress: Any
    on_start: Any=None


@dataclass
class StageResult:
    checkpoint: dict=field(default_factory=dict)
    resource_usage: dict=field(default_factory=dict)
    outputs: list[str]=field(default_factory=list)


class StageProvider(Protocol):
    def execute(self,context: StageContext) -> StageResult: ...


class ExecutionBackend(Protocol):
    def run(self,command: list[str],*,environment: dict,cwd,timeout: int,check_control,progress,log_path,on_start) -> int: ...


class InfrastructureProvider(Protocol):
    """Provisioning is opt-in; no implementation provisions paid resources here."""
    def start_worker(self,request: dict,idempotency_key: str) -> str: ...
    def stop_worker(self,worker_id: str) -> None: ...
    def describe_worker(self,worker_id: str) -> dict: ...


def validate_script(script):
    """Boundary for customer-authored inputs; trusted direct CLI remains compatible."""
    from production.security import reject_secrets
    reject_secrets(script)
    encoded=json.dumps(script,allow_nan=False)
    if len(encoded.encode())>2_000_000:
        raise ValueError('production script exceeds 2 MB')
    if not isinstance(script,dict) or not isinstance(script.get('title'),str) or not 1<=len(script['title'])<=300:
        raise ValueError('script title is required')
    chapters=script.get('chapters',[])
    if not isinstance(chapters,list) or not 1<=len(chapters)<=100:
        raise ValueError('one to 100 chapters required')
    if any(not isinstance(chapter,dict) or not isinstance(chapter.get('beats',[]),list) for chapter in chapters):
        raise ValueError('chapters require narration beat lists')
    beats=[beat for chapter in chapters for beat in chapter.get('beats',[])]
    if not 1<=len(beats)<=2000 or any(not isinstance(b,dict) or not isinstance(b.get('text'),str) or not b['text'].strip() for b in beats):
        raise ValueError('one to 2000 nonempty narration beats required')
    if any(len(b['text'])>10000 for b in beats):
        raise ValueError('narration beat too long')
    from production.music import validate as validate_music
    validate_music(script)
    for name in ('voice','lang'):
        if name in script and (not isinstance(script[name],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',script[name])):
            raise ValueError('invalid voice/language identifier')
    if script.get('topic_terms') and (not isinstance(script['topic_terms'],str) or not re.fullmatch(r'[\w |,-]{1,500}',script['topic_terms'])):
        raise ValueError('customer topic terms must be bounded literal alternatives')
    def walk(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if key in ('photo','local_path','path','font_dir','output_root','ffmpeg','env','command'):
                    raise ValueError('customer script cannot select worker paths, commands or environment')
                if key in ('short_poster',) and (not isinstance(item,str) or not item.startswith('input://')):
                    raise ValueError('local media must use an authorized input reference')
                if key=='music' and (not isinstance(item,list) or any(not isinstance(x,str) or not x.startswith('input://') for x in item)):
                    raise ValueError('music must use authorized input references')
                if key=='series' and (not isinstance(item,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',item)):
                    raise ValueError('invalid bundled series name')
                if key=='backdrop' and item is not None and (not isinstance(item,str) or not item.startswith('File:')):
                    raise ValueError('backdrops must be exact Commons titles')
                if key=='slug':
                    identifier(item)
                walk(item)
        elif isinstance(value,list):
            for item in value:
                walk(item)
    walk(script)
    return json.loads(encoded)

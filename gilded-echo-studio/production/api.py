"""Thin optional FastAPI adapter over the tested control-plane use cases.

No dashboard or authentication backend is invented. Inject a trusted authenticator
and subscription policy. The local app factory uses one explicit bootstrap token.
"""
import os
from pathlib import Path

from production.contracts import AuthorizationError,Conflict,ProductionRequest,StageSpec


def create_app(service,authenticator):
    from fastapi import FastAPI,Depends,Header,HTTPException
    from fastapi.responses import JSONResponse
    from pydantic import BaseModel,ConfigDict,Field
    app=FastAPI(title='Gilded Echo control plane',version='1',docs_url=None,redoc_url=None)
    @app.middleware('http')
    async def bounded_body(request,call_next):
        size=0
        chunks=[]
        async for chunk in request.stream():
            size+=len(chunk)
            if size>2_100_000:
                return JSONResponse(status_code=413,content={'detail':'request body exceeds production limit'})
            chunks.append(chunk)
        request._body=b''.join(chunks)
        response=await call_next(request)
        response.headers['Cache-Control']='no-store'
        return response
    class StageInput(BaseModel):
        model_config=ConfigDict(extra='forbid')
        name: str
        provider: str='studio'
        resource: str='cpu'
        max_attempts: int=Field(default=2,ge=1,le=5)
        timeout_seconds: int=Field(default=7200,ge=1,le=86400)
        approval_before: bool=False
        options: dict=Field(default_factory=dict)
    class ProductionInput(BaseModel):
        model_config=ConfigDict(extra='forbid')
        project_id: str
        script: dict
        stages: list[StageInput]=Field(min_length=1,max_length=20)
        environment: str='local'
        profile: str='balanced'
        budget_usd: str='1.00'
        retention_days: int=Field(default=30,ge=1,le=365)
        reserved_output_seconds: int|None=Field(default=None,ge=1,le=1_000_000)
        premium_credits: int=Field(default=0,ge=0,le=1_000_000)
    class ProjectInput(BaseModel):
        model_config=ConfigDict(extra='forbid')
        name: str=Field(min_length=1,max_length=200)
        workspace_id: str|None=None
    class ResumeInput(BaseModel):
        model_config=ConfigDict(extra='forbid')
        approved: bool=False
    def principal(authorization: str=Header(default='')):
        scheme,_,token=authorization.partition(' ')
        if scheme.lower()!='bearer' or not token:
            raise HTTPException(status_code=401,detail='authentication required')
        try:
            return authenticator.authenticate(token)
        except AuthorizationError:
            raise HTTPException(status_code=401,detail='invalid authentication') from None
    from costs.ledger import FinancialStop
    from compliance.registry import ComplianceStop
    from production.security import RateLimitExceeded
    for error,status in ((ComplianceStop,409),(FinancialStop,409),(AuthorizationError,403),(KeyError,404),(Conflict,409),(ValueError,422),(PermissionError,403)):
        async def handle(request,exc,status=status):
            # Private tracebacks and paths are never returned to customers.
            return JSONResponse(status_code=status,content={'detail':'request is not authorized or not valid for the current production state'})
        app.add_exception_handler(error,handle)
    async def rate_error(request,exc):
        return JSONResponse(status_code=429,content={'detail':'request allowance exhausted'},headers={'Retry-After':'60'})
    app.add_exception_handler(RateLimitExceeded,rate_error)
    async def compliance_error(request,exc):
        return JSONResponse(status_code=409,content={'detail':'Commercial compliance review is unresolved; retrieve the production compliance report'})
    app.add_exception_handler(ComplianceStop,compliance_error)
    @app.post('/projects',status_code=201)
    def project(body: ProjectInput,identity=Depends(principal)):
        return {'project_id':service.create_project(identity,body.name,body.workspace_id)}
    @app.post('/productions',status_code=202)
    def create(body: ProductionInput,identity=Depends(principal),idempotency_key: str|None=Header(default=None)):
        data=body.model_dump()
        data['stages']=[StageSpec(**s) for s in data['stages']]
        return service.create_production(identity,ProductionRequest(**data),idempotency_key)
    @app.get('/productions')
    def listing(limit: int=100,offset: int=0,identity=Depends(principal)):
        return service.list_productions(identity,limit,offset)
    @app.get('/productions/{job_id}')
    def retrieve(job_id: str,identity=Depends(principal)):
        return service.retrieve(identity,job_id)
    @app.get('/productions/{job_id}/progress')
    def progress(job_id: str,after: int=0,identity=Depends(principal)):
        return service.progress(identity,job_id,after)
    @app.post('/productions/{job_id}/cancel',status_code=202)
    def cancel(job_id: str,identity=Depends(principal)):
        return service.cancel(identity,job_id)
    @app.post('/productions/{job_id}/pause',status_code=202)
    def pause(job_id: str,identity=Depends(principal)):
        return service.pause(identity,job_id)
    @app.post('/productions/{job_id}/resume',status_code=202)
    def resume(job_id: str,body: ResumeInput,identity=Depends(principal)):
        return service.resume(identity,job_id,body.approved)
    @app.get('/productions/{job_id}/artifacts')
    def artifacts(job_id: str,identity=Depends(principal)):
        return service.artifacts_list(identity,job_id)
    @app.get('/productions/{job_id}/artifacts/{artifact_id}')
    def artifact(job_id: str,artifact_id: str,identity=Depends(principal)):
        return service.artifact_access(identity,job_id,artifact_id)
    @app.get('/productions/{job_id}/cost-report')
    def cost(job_id: str,identity=Depends(principal)):
        return service.cost_report(identity,job_id)
    @app.get('/productions/{job_id}/compliance-report')
    def compliance(job_id: str,identity=Depends(principal)):
        return service.compliance_report(identity,job_id)
    return app


def local_app():
    from production.__main__ import components
    from production.contracts import Principal
    from production.control import TokenAuthenticator
    token_path=os.environ.get('GILDED_ECHO_API_TOKEN_FILE')
    if not token_path:
        raise ValueError('local API requires a mounted bootstrap-token file; there is no default credential')
    token=Path(token_path).read_text().strip()
    tenant=os.environ.get('GILDED_ECHO_API_TENANT','local')
    _,_,service=components(os.environ.get('GILDED_ECHO_CONTROL_STATE','output/control'))
    identity=Principal(tenant,'bootstrap-operator',frozenset({'admin','platform:admin'}))
    return create_app(service,TokenAuthenticator({token:identity}))

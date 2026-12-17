"""Portable workspace manifests: only relative references cross worker boundaries."""
import json
from pathlib import Path

from production.storage import relative_key

PATH_FIELDS={'local_path','backdrop','photo','short_poster'}


def transform(value,root,materialize=False,key=None):
    root=Path(root).resolve()
    if isinstance(value,dict):
        return {k:transform(v,root,materialize,k) for k,v in value.items()}
    if isinstance(value,list):
        return [transform(item,root,materialize,key) for item in value]
    if isinstance(value,str) and key in PATH_FIELDS|{'music'}:
        if value.startswith('artifact://'):
            relative=relative_key(value[len('artifact://'):])
            target=(root/relative).resolve()
            if not target.is_relative_to(root):
                raise ValueError('portable reference escapes workspace')
            return str(target) if materialize else value
        path=Path(value)
        if path.is_absolute():
            resolved=path.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError('manifest contains a path outside this production workspace')
            return 'artifact://'+resolved.relative_to(root).as_posix() if not materialize else str(resolved)
    return value


def publishable_json(path,root):
    from production.security import redact
    value=json.loads(Path(path).read_text())
    value=transform(value,root)
    # Process commands and ownership paths are private operational metadata.
    if Path(path).name=='cost_report.json':
        for job in value.get('jobs',[]):
            job.pop('identity',None)
            job.pop('pid',None)
    return redact(value)


def resolve_inputs(value,inputs_root):
    if isinstance(value,dict):
        return {key:resolve_inputs(item,inputs_root) for key,item in value.items()}
    if isinstance(value,list):
        return [resolve_inputs(item,inputs_root) for item in value]
    if isinstance(value,str) and value.startswith('input://'):
        path=(Path(inputs_root)/relative_key(value[len('input://'):])).resolve()
        if not path.is_relative_to(Path(inputs_root).resolve()) or not path.is_file():
            raise ValueError('input artifact is missing or outside the workspace')
        return str(path)
    return value

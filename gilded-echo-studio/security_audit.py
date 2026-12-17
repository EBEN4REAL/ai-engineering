"""Audit an installed environment without installing/resolving its production deps.

Run with the isolated requirements-security.txt environment. Metadata enumeration
uses the supplied trusted Python interpreter and never includes credential URLs.
Incomplete/failed checks remain failures, never 'zero vulnerabilities'.
"""
import argparse
import datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory-python',default=sys.executable)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    snapshot=subprocess.run([args.inventory_python,'-c',
        'import importlib.metadata,json; print(json.dumps(sorted({(d.metadata["Name"],d.version) for d in importlib.metadata.distributions()})))'],
        capture_output=True,text=True,check=True,timeout=30)
    inventory=json.loads(snapshot.stdout)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='gilded-dependency-audit-') as temporary:
        requirements=Path(temporary)/'inventory.txt'
        requirements.write_text(''.join(f'{name}=={version}\n' for name,version in inventory))
        try:
            result=subprocess.run([sys.executable,'-m','pip_audit','--no-deps','--disable-pip','-r',str(requirements),'-f','json'],
                capture_output=True,text=True,timeout=300)
            try:
                findings=json.loads(result.stdout)
            except ValueError:
                findings=None
            skipped=[r for r in (findings or {}).get('dependencies',[]) if r.get('skip_reason')]
            complete=result.returncode in (0,1) and findings is not None and not skipped
            exit_code=result.returncode if complete else 2
            report={'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
                'scope':'Python packages installed in the requested interpreter; excludes OS packages, model weights and uninstalled image dependencies',
                'complete':complete,'exit_code':exit_code,'auditor_exit_code':result.returncode,'inventory':inventory,
                'findings':findings,'diagnostic':result.stderr[-12000:]}
        except subprocess.TimeoutExpired:
            report={'complete':False,'exit_code':2,'inventory':inventory,'diagnostic':'Advisory lookup timed out; no security conclusion'}
            exit_code=2
        args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'report':str(args.output),'complete':report['complete'],'exit_code':exit_code}))
    return exit_code


if __name__=='__main__':
    raise SystemExit(main())

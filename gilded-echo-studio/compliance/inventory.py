"""Initial installed/declaration inventory and CycloneDX SBOM, without importing AI."""
import datetime as dt
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import quote
import uuid

from compliance.provenance import atomic_json,checksum,public_url
from compliance.registry import ROOT


def collect(output,project_root=ROOT):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    project_root=Path(project_root)
    packages=[];components=[]
    for dist in sorted(importlib.metadata.distributions(),key=lambda d:d.metadata.get('Name','').lower()):
        name=dist.metadata.get('Name','unknown');normalized=re.sub(r'[-_.]+','-',name).lower()
        version=dist.version
        expression=dist.metadata.get('License-Expression')
        declared=dist.metadata.get('License')
        classifiers=[c for c in dist.metadata.get_all('Classifier',[]) if c.startswith('License ::')]
        texts=[]
        for file in dist.files or []:
            label=str(file);leaf=Path(label).name.lower()
            # Read only declared licence/notice files owned by the distribution.
            if not (leaf.startswith(('license','licence','copying','notice','copyright')) or '/licenses/' in label):
                continue
            source=Path(dist.locate_file(file))
            if not source.is_file() or source.is_symlink():continue
            relative=Path('licenses')/(normalized+'-'+version)/label.split('.dist-info/',1)[-1]
            if '..' in relative.parts:continue
            target=output/relative;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
            texts.append({'file':relative.as_posix(),'sha256':checksum(target),'bytes':target.stat().st_size})
        if declared and len(declared)>180:
            relative=Path('licenses')/(normalized+'-'+version)/'DECLARED_LICENSE.txt'
            (output/relative).parent.mkdir(parents=True,exist_ok=True)
            (output/relative).write_text(declared)
            texts.append({'file':relative.as_posix(),'sha256':checksum(output/relative),'bytes':(output/relative).stat().st_size})
        urls=[]
        for entry in dist.metadata.get_all('Project-URL',[]):
            url=public_url(entry.partition(',')[2].strip())
            if url:urls.append(url)
        raw_metadata=dist.read_text('METADATA') or ''
        license_label=expression or (declared.strip() if declared and len(declared.strip())<=180 else None)
        concerns=[]
        combined=' '.join([expression or '',declared or '',*classifiers])
        if re.search(r'GNU|\b[AL]?GPL',combined,re.I):concerns.append('Copyleft/combination/distribution obligations need component-specific review; not an automatic video-output licence.')
        if not expression and not declared and not classifiers:concerns.append('No usable licence metadata declared; inspect bundled notices and upstream source.')
        if not texts:concerns.append('No bundled licence/notice file captured from declared distribution files.')
        row={'name':name,'version':version,'purl':'pkg:pypi/'+normalized+'@'+quote(version,safe='.'),
            'declared_license_expression':expression,'declared_license_label':license_label,
            'license_classifiers':classifiers,'license_files':texts,'project_urls':sorted(set(urls)),
            'metadata_sha256':hashlib.sha256(raw_metadata.encode()).hexdigest(),
            'requires_dist':dist.metadata.get_all('Requires-Dist',[]),'review_status':'pending_review',
            'evidence_basis':'Installed distribution metadata and bundled licence texts; not independent legal approval',
            'concerns':concerns}
        packages.append(row)
        component={'type':'library','bom-ref':row['purl'],'name':name,'version':version,'purl':row['purl'],
            'properties':[{'name':'gilded-echo:review-status','value':'pending_review'},
                          {'name':'gilded-echo:metadata-sha256','value':row['metadata_sha256']}]}
        if expression:component['licenses']=[{'expression':expression}]
        elif license_label:component['licenses']=[{'license':{'name':license_label}}]
        else:component['licenses']=[{'license':{'name':'NOASSERTION - inspect inventory licence evidence'}}]
        if urls:component['externalReferences']=[{'type':'website','url':u} for u in sorted(set(urls))]
        components.append(component)
    declarations=[]
    for file in sorted(project_root.glob('requirements*.txt')):
        entries=[]
        for line in file.read_text().splitlines():
            line=line.strip()
            if line and not line.startswith(('#','-')):entries.append(line)
        declarations.append({'file':file.name,'sha256':checksum(file),'requirements':entries})
    now=dt.datetime.now(dt.timezone.utc).isoformat()
    native=[]
    if shutil.which('dpkg-query'):
        result=subprocess.run(['dpkg-query','-W','-f=${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\t${Architecture}\n'],
                              check=True,capture_output=True,text=True,timeout=30)
        for line in result.stdout.splitlines():
            name,version,source_name,source_version,arch=line.split('\t')
            source=Path('/usr/share/doc')/name.split(':')[0]/'copyright'
            notice=None
            if source.is_file():
                relative=Path('native_notices')/(re.sub(r'[^a-zA-Z0-9_.-]','_',name)+'-copyright')
                (output/relative).parent.mkdir(exist_ok=True)
                shutil.copyfile(source,output/relative)
                notice={'file':str(relative),'sha256':checksum(output/relative)}
            native.append({'name':name,'version':version,'architecture':arch,'source_package':source_name or name,
                'source_version':source_version or version,'copyright_notice':notice,'review_status':'pending_review',
                'source_offer_status':'not established by this inventory'})
            purl='pkg:deb/debian/'+quote(name.split(':')[0],safe='')+'@'+quote(version,safe='.')+'?arch='+quote(arch)
            components.append({'type':'application','bom-ref':purl,'name':name,'version':version,'purl':purl,
                'properties':[{'name':'gilded-echo:review-status','value':'pending_review'}]})
    inventory={'schema_version':1,'generated_at':now,'scope':'This Python interpreter plus repository requirement declarations. No automatic licence approval.',
        'legal_clearance':False,'packages':packages,'native_packages':native,'requirement_declarations':declarations,
        'limitations':['Model weights, voices, native system libraries, fonts, media and service contracts require separate evidence.',
            'Installed metadata may be incomplete or inaccurate; nested vendored components are not exhaustively decomposed.',
            'Declared but uninstalled requirements are listed without claiming their wheel contents were inspected.',
            'Dependency relationships/extras/environment markers are not exhaustively resolved by this initial SBOM.']}
    atomic_json(output/'software_inventory.json',inventory)
    bom={'bomFormat':'CycloneDX','specVersion':'1.6','serialNumber':'urn:uuid:'+str(uuid.uuid4()),'version':1,
         'metadata':{'timestamp':now,'component':{'type':'application','name':'Gilded Echo Studio'},
             'properties':[{'name':'gilded-echo:scope','value':'Initial installed Python component inventory; see software_inventory.json for exclusions'}]},
         'components':components}
    atomic_json(output/'sbom.cdx.json',bom)
    lines=['# Captured Python distribution notices','',
           'These are declared distribution licences, not a legal clearance or a complete corresponding-source offer.','']
    for row in packages:
        lines.extend([f"## {row['name']} {row['version']}",f"Declared licence: {row['declared_license_expression'] or row['declared_license_label'] or 'Unresolved'}",'',
            *[f"- [{r['file']}]({r['file']}) — SHA-256 {r['sha256']}" for r in row['license_files']],
            *[f'- Review: {issue}' for issue in row['concerns']],''])
    (output/'DEPENDENCY_NOTICES.md').write_text('\n'.join(lines)+'\n')
    return {'packages':len(packages),'native_packages':len(native),'licence_files':sum(len(r['license_files']) for r in packages),
            'packages_with_concerns':sum(bool(r['concerns']) for r in packages),'directory':str(output),'legal_clearance':False}

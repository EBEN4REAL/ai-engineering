"""Observe actual tool/font configuration without downloading or loading models."""
import functools
import json
import os
from pathlib import Path
import subprocess

from compliance.provenance import checksum,runtime_use


@functools.lru_cache(maxsize=16)
def ffmpeg_identity(binary,mtime,size):
    result=subprocess.run([binary,'-version'],capture_output=True,text=True,timeout=15,check=True)
    text=result.stdout+result.stderr
    config=next((line for line in text.splitlines() if line.startswith('configuration:')),'')
    flags=[p for p in config.split() if p.startswith(('--enable-','--disable-'))]
    return {'version':text.splitlines()[0],'sha256':checksum(binary) if Path(binary).is_file() else None,
            'build_flags':flags,'observed_license_class':'nonredistributable-nonfree' if '--enable-nonfree' in flags else
            'GPL-3.0-or-later' if '--enable-gpl' in flags and '--enable-version3' in flags else
            'GPL-2.0-or-later' if '--enable-gpl' in flags else 'LGPL; inspect linked components'}


def record_render_environment():
    record_software_environment()
    import settings
    config=settings.get()
    binary=Path(config.ffmpeg)
    stat=binary.stat() if binary.is_file() else None
    facts=ffmpeg_identity(config.ffmpeg,stat.st_mtime_ns if stat else None,stat.st_size if stat else None)
    runtime_use('render_environment','ffmpeg',provider_id='ffmpeg',**facts)
    record_font_environment()


def record_font_environment():
    import settings
    config=settings.get()
    if config.font_dir:
        manifest=config.font_dir/'font_manifest.json'
        if manifest.exists():
            for row in json.loads(manifest.read_text()):
                file=config.font_dir/row['file']
                runtime_use('font',row['file'],provider_id=row['provider_id'],sha256=checksum(file),source_filename=row['source_filename'])
        else:
            runtime_use('font','custom-font-bundle',provider_id='fonts-custom',identity_gap='No verified font manifest in configured font directory')
    else:
        runtime_use('font','macOS-system-fonts',provider_id='fonts-apple',identity_gap='Exact OS/font licence and embedding conditions require review')


@functools.lru_cache(maxsize=1)
def software_identity():
    import importlib.metadata
    from compliance.provenance import digest
    return digest(sorted((d.metadata.get('Name'),d.version) for d in importlib.metadata.distributions()))


def record_software_environment():
    from compliance.registry import ROOT
    candidates=[Path('/opt/gilded-compliance/sbom.cdx.json'),ROOT/'docs/software/sbom.cdx.json']
    path=next((p for p in candidates if p.is_file()),None)
    runtime_use('software_bundle','python-environment',provider_id='python-packages',
        installed_versions_sha256=software_identity(),sbom_sha256=checksum(path) if path else None,
        scope='Installed version identities and captured notices; embedded native/model components require separate review')

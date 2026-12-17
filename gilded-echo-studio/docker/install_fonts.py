"""Use redistributable Linux fonts; never copy Apple/Microsoft proprietary fonts."""
from pathlib import Path
import hashlib
import json
import shutil

root=Path('/opt/gilded-fonts')
root.mkdir(exist_ok=True)
fonts=Path('/usr/share/fonts/truetype')
mapping={
 'heavy':'dejavu/DejaVuSans-Bold.ttf','bold':'dejavu/DejaVuSans-Bold.ttf',
 'demi':'dejavu/DejaVuSans-Bold.ttf','medium':'dejavu/DejaVuSans.ttf',
 'regular':'dejavu/DejaVuSans.ttf','light':'dejavu/DejaVuSans.ttf',
 'serif':'dejavu/DejaVuSerif.ttf','serif_bold':'dejavu/DejaVuSerif-Bold.ttf',
 'quote':'dejavu/DejaVuSerif.ttf','quote_mark':'dejavu/DejaVuSerif.ttf',
 'ui':'dejavu/DejaVuSans.ttf','ui_bold':'dejavu/DejaVuSans-Bold.ttf',
 'impact':'liberation2/LiberationSans-Bold.ttf'}
manifest=[]
for name,path in mapping.items():
    source=fonts/path
    if not source.exists():
        source=next(fonts.rglob(Path(path).name))
    shutil.copyfile(source,root/(name+'.ttf'))
    manifest.append({'file':name+'.ttf','source_filename':source.name,
        'provider_id':'fonts-liberation' if 'Liberation' in source.name else 'fonts-dejavu',
        'sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
(root/'font_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
# Preserve complete distribution notices alongside the copied font files.
notices=Path('/opt/gilded-notices/fonts');notices.mkdir(parents=True,exist_ok=True)
for package in ('fonts-dejavu-core','fonts-liberation2'):
    source=Path('/usr/share/doc')/package/'copyright'
    if not source.is_file():raise RuntimeError('Required font copyright notice missing: '+package)
    shutil.copyfile(source,notices/(package+'-copyright'))
shutil.copytree('/usr/share/common-licenses',notices/'common-licenses',dirs_exist_ok=True)

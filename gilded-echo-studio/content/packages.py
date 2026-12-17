"""Reference approved masters; prepare metadata without repeating production."""
import json
import math
from pathlib import Path
import re
import subprocess

from compliance.provenance import atomic_json,checksum,digest
from production.security import redact,reject_secrets
from production.storage import relative_key

TARGETS={'youtube_long':('youtube','long_form'),'youtube_short':('youtube','short'),
    'facebook_video':('facebook','long_form'),'facebook_reel':('facebook','short'),
    'instagram_reel':('instagram','short'),'tiktok':('tiktok','short')}
REPORTS=('compliance_report.json','compliance_report.md','content_provenance.json','research_manifest.json',
         'fact_check.md','attribution.json','attribution.csv','cost_report.json','cost_report.md',
         'production_manifest.json','performance_report.json','quality_report.json')


def confined(root,name):
    root=Path(root).resolve();path=root/relative_key(name)
    if not path.resolve().is_relative_to(root):raise PermissionError('content path escapes production')
    current=path
    while current!=root:
        if current.is_symlink():raise PermissionError('content symlinks are not allowed')
        current=current.parent
    return path


def probe(path):
    import settings
    result=subprocess.run([settings.get().ffprobe,'-v','error','-protocol_whitelist','file,pipe',
        '-show_streams','-show_format','-of','json',str(path)],capture_output=True,text=True,timeout=30,check=True)
    data=json.loads(result.stdout);video=next(s for s in data['streams'] if s['codec_type']=='video')
    seconds=float(data['format']['duration'])
    if not math.isfinite(seconds) or seconds<=0:raise ValueError('invalid video duration')
    return {'duration_seconds':seconds,'width':video['width'],'height':video['height'],'codec':video['codec_name'],
            'audio_codec':next((s['codec_name'] for s in data['streams'] if s['codec_type']=='audio'),None)}


def file_record(root,name,media=False):
    path=confined(root,name)
    if not path.is_file():return {'path':name,'missing':True}
    row={'path':name,'sha256':checksum(path),'bytes':path.stat().st_size}
    if media:
        try:row.update(probe(path))
        except (OSError,ValueError,KeyError,StopIteration,subprocess.SubprocessError):row['technical_error']='Video probe failed; review or replace this master'
    return row


def ass_subtitles(path):
    """Merge repeated karaoke highlights; reuse actual timing, no transcription."""
    cues=[]
    def seconds(value):
        h,m,s=value.split(':');return int(h)*3600+int(m)*60+float(s)
    for line in Path(path).read_text().splitlines():
        if not line.startswith('Dialogue:'):continue
        fields=line.partition(':')[2].split(',',9)
        if len(fields)!=10:continue
        start,end=seconds(fields[1]),seconds(fields[2])
        text=re.sub(r'\{[^}]*\}','',fields[9]).replace(r'\N','\n').replace(r'\n','\n').strip()
        if not text or end<=start:continue
        if cues and cues[-1][2]==text and abs(cues[-1][1]-start)<0.05:cues[-1]=(cues[-1][0],end,text)
        else:cues.append((start,end,text))
    def stamp(value):
        ms=round(value*1000);return f'{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}'
    return ''.join(f'{n}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n' for n,(a,b,text) in enumerate(cues,1))


def ensure_derivatives(script,root):
    """Only missing covers/subtitle sidecars; never encode or modify master video."""
    import settings,media_process,manifests
    validate_keys(script)
    root=Path(root)
    masters=[(script.get('slug','production')+'.mp4',root/'thumbnails',('master_A','master_B'))]
    for n,spec in enumerate(script.get('shorts',[]),1):
        stem=f'{n:02d}_{spec["slug"]}'
        ass=confined(root,'shorts/'+stem+'.ass');srt=confined(root,'shorts/'+stem+'.srt')
        if ass.is_file() and not srt.exists():srt.write_text(ass_subtitles(ass))
        if srt.is_file():
            vtt=srt.with_suffix('.vtt')
            if not vtt.exists():vtt.write_text(manifests.srt_to_vtt(srt.read_text()))
        masters.append(('shorts/'+stem+'.mp4',root/'shorts/thumbnails',(stem,)))
    for name,folder,names in masters:
        source=confined(root,name)
        if not source.is_file():continue
        folder.mkdir(parents=True,exist_ok=True)
        existing=list(folder.glob('*.jpg'))
        if len(names)>1 and len(existing)>=len(names):continue
        for index,stem in enumerate(names):
            target=folder/(stem+'.jpg')
            if target.exists():continue
            size='1280:720' if len(names)>1 else '1080:1920'
            part=target.with_name(target.stem+'.part.jpg')
            try:
                media_process.run([settings.get().ffmpeg,'-v','error','-y','-threads','2','-filter_threads','2',
                    '-protocol_whitelist','file,pipe','-ss',str(0.5+index),'-i',str(source),'-frames:v','1','-vf',
                    f'scale={size}:force_original_aspect_ratio=increase,crop={size}'+(',eq=contrast=1.04:saturation=0.9' if index else ''),'-threads','2',str(part)],
                    timeout=60,check=True)
                if not part.is_file():raise RuntimeError('cover extraction produced no frame')
                part.replace(target)
                from compliance.provenance import derived
                derived(target,source,f'Cover extracted at {0.5+index} seconds; scaled/cropped to {size}'+('; contrast/saturation variation' if index else ''))
            finally:part.unlink(missing_ok=True)


def validate_keys(script):
    names=[script.get('slug','production'),*[s.get('slug') for s in script.get('shorts',[])]]
    if any(not isinstance(s,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,180}',s) for s in names) or len(set(names[1:]))!=len(names[1:]) or 'documentary' in names[1:]:
        raise ValueError('unique safe production/Short identifiers required')


def inspect(script,root,production_id=None):
    root=Path(root).resolve();reject_secrets(script)
    validate_keys(script)
    slug=script.get('slug','production');relative_key(slug)
    if '/' in slug:raise ValueError('single production slug required')
    production_id=production_id or slug
    # Reports are regenerated independently. Hashing them here would create a
    # cycle with the compliance report's binding to publishing_manifest.json.
    required_reports={'compliance_report.json','compliance_report.md','content_provenance.json','cost_report.json'}
    common=[{'path':n,'required':n in required_reports,'missing':not confined(root,n).is_file()} for n in REPORTS]
    chapters=[]
    timeline_path=root/'timeline.json'
    if timeline_path.is_file():
        timeline=json.loads(timeline_path.read_text())
        for beat in timeline.get('beats',[]):
            chapter=beat.get('chapter',0)
            if chapter not in [c['chapter'] for c in chapters]:
                chapters.append({'chapter':chapter,'seconds':0.0 if not chapters else beat.get('card_start',beat['start']),
                    'title':script['chapters'][chapter].get('title',f'Chapter {chapter+1}')})
    items=[]
    for index,spec in enumerate([script,*script.get('shorts',[])]):
        kind='long_form' if index==0 else 'short'
        stem=slug if index==0 else f'{index:02d}_{spec["slug"]}'
        video=(stem+'.mp4') if index==0 else 'shorts/'+stem+'.mp4'
        media=file_record(root,video,True)
        image_folder=root/('thumbnails' if index==0 else 'shorts/thumbnails')
        covers=[file_record(root,p.relative_to(root).as_posix()) for p in sorted(image_folder.glob('*.jpg'))
            if index==0 or p.stem.startswith(f'{index:02d}_')]
        subtitle_names=['captions.srt','captions.vtt'] if index==0 else ['shorts/'+stem+'.srt','shorts/'+stem+'.vtt']
        subtitles=[file_record(root,n) for n in subtitle_names]
        concerns=[]
        if any(r['required'] and r['missing'] for r in common):concerns.append('Required compliance/provenance/cost report missing')
        if media.get('missing'):concerns.append('Final master video missing')
        if media.get('technical_error'):concerns.append(media['technical_error'])
        if not media.get('audio_codec') and not media.get('missing'):concerns.append('Audio stream missing or unverified')
        if len(covers)<(2 if index==0 else 1):concerns.append('Thumbnail variations/cover images missing')
        if any(s.get('missing') for s in subtitles):concerns.append('Subtitle sidecars missing')
        if index and not all((spec.get('editorial') or {}).get(k) for k in ('hook','context','conclusion')):
            concerns.append('Standalone hook, narrative context and satisfying conclusion require editorial review')
        if index and media.get('width',0)>=media.get('height',0) and not media.get('missing'):concerns.append('Short master must be vertical; create an approved derivative only when required')
        platforms={}
        for target,(platform,format_) in TARGETS.items():
            if format_!=kind:continue
            override=(spec.get('platform_metadata') or {}).get(target,{})
            title=override.get('title') or spec.get('title') or script['title']
            description=override.get('description',spec.get('description',spec.get('summary','')))
            hashtags=override.get('hashtags',spec.get('hashtags',script.get('hashtags',[])))
            if not isinstance(title,str) or not isinstance(description,str) or not isinstance(hashtags,list) or any(not isinstance(h,str) for h in hashtags):raise ValueError('invalid publishing metadata')
            platforms[target]={'platform':platform,'format':kind,'title':title,'description':description,'hashtags':hashtags,
                'title_variations':spec.get('titles',[title]),
                'chapters':chapters if index==0 else [],'parent_documentary':production_id if index else None,
                'related_video_remote_id':None,'disclosure_required_review':True,'privacy':'private',
                'attribution_and_citations':['compliance_report.md','attribution.csv','research_manifest.json'],
                'research_citations':script.get('research',[]),
                'copyright_attribution_report':'compliance_report.md',
                'ai_disclosure_recommendation':spec.get('disclosure',script.get('disclosure','Review narration, synthetic scenes, music and the destination disclosure setting; never label synthetic material as genuine archive.')),
                'notes':['Adapt wording/CTA to this destination; related-video controls require actual platform support.',
                         'Retain required credits; do not silently truncate attribution or research citations.',
                         'Verify current account/API codec, duration, aspect-ratio and cover requirements before upload. Reuse this master when compatible.'],
                'codec_compatibility_review':media.get('codec')!='h264'}
            if platform=='youtube' and (len(title)>100 or len(description.encode())>5000):concerns.append(target+': YouTube title/description needs editing; mandatory credits must be retained')
        item={'key':'documentary' if index==0 else spec['slug'],'kind':kind,'parent_key':None if index==0 else 'documentary',
            'production_id':production_id,'title':spec.get('title',script['title']),'master':media,'covers':covers,'subtitles':subtitles,
            'reports':common,'chapters':chapters if index==0 else [],'source_beats':spec.get('beats') if index else None,
            'editorial':spec.get('editorial',{}),'platforms':platforms,'concerns':concerns,
            'watermark_free':'Requires human inspection of the original master; no platform watermark is added by packaging'}
        item=redact(item);item['fingerprint']=digest(item);items.append(item)
    by_hash={}
    for item in items:
        sha=item['master'].get('sha256')
        if sha:by_hash.setdefault(sha,[]).append(item['key'])
    duplicates=[v for v in by_hash.values() if len(v)>1]
    overlaps=[]
    for i,a in enumerate(items[1:]):
        for b in items[i+2:]:
            left,right=a.get('source_beats'),b.get('source_beats')
            if not left or not right:continue
            sa=set(range(left[0],left[1]+1));sb=set(range(right[0],right[1]+1))
            ratio=len(sa&sb)/max(1,min(len(sa),len(sb)))
            if ratio>=0.6:overlaps.append({'items':[a['key'],b['key']],'overlap_ratio':round(ratio,3)})
    return {'schema_version':1,'production_id':production_id,'script_sha256':digest(script),'items':items,
        'exact_duplicates':duplicates,'overlapping_short_selections':overlaps,'target_shorts':script.get('content_targets',{}).get('shorts_per_documentary',5),'generated_shorts':len(items)-1,
        'approval':'draft','published':False,'live_api_configured':False,
        'notes':['Five documentaries and 25 Shorts weekly are configurable planning targets, not generated-output or engagement guarantees.']}


def write(script,root,production_id=None,*,derivatives=False):
    if derivatives:ensure_derivatives(script,root)
    catalog=inspect(script,root,production_id)
    root=Path(root)
    for item in catalog['items']:
        for target,metadata in item['platforms'].items():
            folder=confined(root,'publishing/'+item['key']+'/'+target);folder.mkdir(parents=True,exist_ok=True)
            atomic_json(folder/'metadata.json',metadata)
            (folder/'UPLOAD.md').write_text(upload_text(item,metadata))
    atomic_json(root/'publishing_manifest.json',catalog)
    return catalog


def upload_text(item,metadata):
    return ('# Upload preparation\n\nLocal preparation only. Nothing has been published. Confirm editorial, rights, watermark and destination approval.\n\n'+
        'Master: '+item['master']['path']+'\n\nTitle: '+metadata['title']+'\n\n'+metadata['description']+'\n\n'+
        ' '.join(metadata['hashtags'])+'\n\n'+metadata['ai_disclosure_recommendation']+
        '\n\nAttach the listed covers/subtitles and retain compliance-package credits/citations. Select required disclosure in the destination upload interface.\n\n'+
        '\n'.join('- '+note for note in metadata['notes'])+'\n')

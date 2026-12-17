"""Online-first documentary renderer. Run from the Gilded Echo project root."""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import requests
from PIL import Image, ImageOps

from costs import runtime as financial
import asset_cache
import media_process
import lifecycle
import settings

FPS = 30
W, H = 1920, 1080


def run(*args, cwd=None):
    command = list(map(str, args))
    if Path(command[0]).name == 'ffmpeg':
        command[0] = settings.get().ffmpeg
    media_process.run(command, timeout=settings.ffmpeg_timeout(60), check=True, cwd=cwd)


def duration(path):
    return float(media_process.check_output([settings.get().ffprobe,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)], text=True, timeout=30))


def save_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    temp.replace(path)


def key_from_env():
    # The Pixabay key: environment first, then the project's .env (settings.secret). Never print it.
    return settings.secret('PIXABAY_API_KEY')


def get_json(url, params, cache):
    # Never write the API key to disk or print request URLs containing it.
    identity = [url, {k:v for k,v in params.items() if k != 'key'}]
    path = cache / (hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()+'.json')
    if path.exists() and time.time()-path.stat().st_mtime < 86400:
        return json.loads(path.read_text())
    try:
        response = financial.http_get(url, params=params, timeout=25, headers={'User-Agent':'GildedEchoStudio/2.0'})
    except requests.RequestException:
        raise RuntimeError('Provider connection failed') from None
    if response.status_code != 200:
        raise RuntimeError(f'Provider HTTP {response.status_code}')
    data = response.json()
    save_json(path,data)
    return data


def pixabay(query, key, cache, video):
    from compliance.registry import check_retrieval
    check_retrieval('Pixabay')
    if not key:
        return []
    params = {'key':key,'q':query[:100],'safesearch':'true','per_page':12}
    if video:
        params['video_type']='film'
    else:
        params.update(orientation='horizontal',min_width=1280,min_height=720)
    url = 'https://pixabay.com/api/videos/' if video else 'https://pixabay.com/api/'
    results=[]
    for hit in get_json(url,params,cache).get('hits',[]):
        if video:
            variants = [v for v in hit.get('videos',{}).values() if v.get('url') and v.get('width',0)>=1280 and v.get('height',0)>=720 and v['width']/v['height']>=1.3 and hit.get('duration',0)>=4]
            if not variants: continue
            v=min(variants,key=lambda x:abs(x['width']-1920))
            media,w,h=v['url'],v['width'],v['height']
        else:
            media,w,h=hit.get('largeImageURL'),hit.get('imageWidth',0),hit.get('imageHeight',0)
        if not media: continue
        results.append(dict(id=f"pixabay-{video}-{hit['id']}",provider='Pixabay',kind='video' if video else 'image',title=hit.get('tags',''),url=media,source=hit.get('pageURL'),artist=hit.get('user'),license='Pixabay Content License',license_url='https://pixabay.com/service/license-summary/',width=w,height=h))
    return results


def openverse(query,cache):
    from compliance.registry import check_retrieval
    check_retrieval('Openverse')
    results=[]
    data=get_json('https://api.openverse.org/v1/images/',{'q':query,'license':'cc0,pdm,by','page_size':12,'mature':'false'},cache)
    for h in data.get('results',[]):
        if h.get('license') not in {'cc0','pdm','by'} or not h.get('url') or not h.get('license_url') or not h.get('foreign_landing_url'): continue
        if h.get('license')=='by' and not h.get('creator'): continue
        if (h.get('width') or 0)<1000 or (h.get('height') or 0)<600: continue
        results.append(dict(id='openverse-'+h['id'],provider='Openverse',kind='image',title=h.get('title'),url=h['url'],source=h['foreign_landing_url'],artist=h.get('creator'),license=h['license'],license_url=h['license_url'],width=h['width'],height=h['height']))
    return results


def wiki(query,retriever):
    return [dict(a,id='wiki-'+hashlib.sha256(a['original_url'].encode()).hexdigest()[:20],provider='Wikimedia',kind='image') for a in retriever.search(query)]


def download(url,path,session,max_bytes=60*1024*1024):
    # Wikimedia answers HTTP 429 to User-Agents without contact info, so use the
    # retriever's session (contact + retry/backoff) for Wikimedia hosts only;
    # other hosts get the generic agent so the contact is not shared with them.
    if path.exists() and path.stat().st_size: return asset_cache.intern(path)
    host=urlparse(url).hostname or ''
    wikimedia=host=='wikimedia.org' or host.endswith('.wikimedia.org')
    getter=session.get if wikimedia else financial.http_get
    headers=None if wikimedia else {'User-Agent':'GildedEchoStudio/2.0'}
    temp=path.with_suffix('.part')
    try:
        count=0
        with financial.operation('external-media','media_retrieval',{'download_bytes':max_bytes+65536},
                                 billing='nonpremium') as usage:
            try:
                with getter(url,stream=True,timeout=(10,35),headers=headers) as r:
                    if r.status_code!=200: raise ValueError(f'Media HTTP {r.status_code}')
                    with temp.open('wb') as f:
                        for chunk in r.iter_content(65536):
                            financial.check()
                            count+=len(chunk)
                            if count>max_bytes: raise ValueError('Media exceeds size limit')
                            f.write(chunk)
            finally:
                usage.record({'download_bytes':count})
        temp.replace(path)
        from compliance.provenance import retrieved
        retrieved(path,url)
    finally:
        temp.unlink(missing_ok=True)
    return asset_cache.intern(path)


def materialize(asset, folder, session):
    # Only download a bounded shortlist for the specific production shot.
    ident=hashlib.sha256(asset['url'].encode()).hexdigest()[:24]
    raw=folder/(ident+('.mp4' if asset['kind']=='video' else '.raw'))
    download(asset['url'],raw,session)
    poster=folder/(ident+'.jpg')
    if not poster.exists():
        if asset['kind']=='video':
            run(settings.get().ffmpeg,'-v','error','-y','-ss','1','-i',raw,'-frames:v','1','-vf','scale=960:-2',poster)
        else:
            with Image.open(raw) as im:
                im=ImageOps.exif_transpose(im).convert('RGB')
                if im.width<800 or im.height<500: raise ValueError('Low resolution image')
                im.thumbnail((2560,2560)); im.save(poster,quality=95)
    chosen=raw if asset['kind']=='video' else poster
    from compliance.provenance import attach
    attach(asset,chosen,source_path=raw,changes=[] if asset['kind']=='video' else ['converted to RGB JPEG','EXIF orientation applied','thumbnail scaled to at most 2560 pixels'])
    return chosen,poster


# Free sources rarely have literal matches for abstract topics ("financial
# crisis") but do have public-domain history paintings and reenactments that show
# people. Matching non-map, non-coin shots search these first; all matching
# topics contribute, in table order.
TOPIC_VARIANTS = [
    (r'attila|\bhuns?\b', ['Meeting of Leo the Great and Attila Raphael', 'Attila the Hun painting']),
    (r'vandal|genseric|carthage', ['Genseric sacking Rome Bryullov', 'Vandals sack of Rome painting']),
    (r'visigoth|alaric|\bsack|siege|\b410\b', ['Sack of Rome by the Visigoths painting', 'Alaric entering Rome painting']),
    (r'barbarian|germanic|suevi|\balans\b|invasion|tribes', ['barbarian invasion Roman Empire painting', 'Germanic warriors reenactment']),
    (r'senat|politic|corrupt|brib|official|governor', ['Cicero Denounces Catiline', 'Roman Senate historical painting', 'Death of Caesar painting']),
    (r'\btax|treasury', ['Roman tax payment relief', 'Roman Senate historical painting']),
    (r'slave', ['Roman slave market painting', 'ancient Roman slaves painting']),
    (r'legion|soldier|militar|mercenar|mutiny|armou?r|equipment|standard|battle', ['Roman legion reenactment', 'Roman legionary reenactment', 'Roman battle painting']),
    (r'\blaw\b|legal|codex|juris|justinian|manuscript', ['Justinian mosaic Ravenna', 'Corpus Juris Civilis manuscript']),
    (r'declin|decaden|crisis|financ|econom|inflation|citizen|protest|\bcity\b|\blife\b', ['Romans of the Decadence Couture', 'ancient Roman daily life painting', 'The Course of Empire Destruction Cole']),
]


def topic_variants(low):
    # Infrastructure is better shown by real photographs than by paintings.
    if re.search(r'\broads?\b|aqueduct|\bwalls?\b|architect|concrete',low): return []
    found=[v for pattern,variants in TOPIC_VARIANTS if re.search(pattern,low) for v in variants]
    return list(dict.fromkeys(found))[:3]


def query_variants(query, human):
    q=re.sub(r'\bruinss\b','ruins',query.strip(),flags=re.I)
    result=[q]
    low=q.lower()
    topics=topic_variants(low)
    if 'honorius' in low and human:
        result = ['The Favourites of the Emperor Honorius', 'Waterhouse Honorius', q]
    elif 'honorius' in low and 'coin' in low:
        result += ['Honorius solidus', 'Honorius Roman coin', 'Honorius nummus']
    elif 'coin' in low:
        result += [re.sub(r'\b(with|showing|depicting)\b','',q,flags=re.I), 'late Roman imperial coinage'] if 'roman' in low else [q.replace('with','')]
    elif 'map' not in low and topics:
        result = topics+[q]
    elif 'roman' in low or 'rome' in low:
        if 'map' in low: result += ['Western Roman Empire map', 'Roman Empire 476 map']
        elif re.search(r'soldier|military|army|legion|battle|camp|fort',low):
            result += ['Roman legion reenactment','Roman soldiers reenactment'] if human else ['Roman fort ruins','Roman military archaeological site']
        elif human and re.search(r'emperor|senate|politic|palace',low): result += ['Roman emperor historical painting','Roman imperial court historical artwork']
        elif human: result += ['Roman historical reenactment','ancient Roman people historical painting']
        elif 'ruins' in low: result += ['late Roman archaeological ruins','Roman archaeological site']
    elif human: result += [q+' reenactment']
    return list(dict.fromkeys(' '.join(x.split()) for x in result))[:4]


# Reviewed historical artwork, resolved by exact Commons filename rather than search.
CURATED = {
    'honorius': {
        'filename': 'File:J. W. Waterhouse - The favourites of the Emperor Honorius - Google Art ProjectFXD.jpg',
        'artist': 'John William Waterhouse',
        'title': 'The Favourites of the Emperor Honorius (1883)',
    },
}


def curated_asset(shot, assets, retriever, used):
    q = shot['query'].lower()
    if 'honorius' not in q or not re.search(r'painting|artwork|portrait', q):
        return None
    entry = CURATED['honorius']
    response = retriever.session.get(retriever.API_URL, params={
        'maxlag': 5,
        'action': 'query', 'format': 'json', 'formatversion': 2,
        'titles': entry['filename'], 'prop': 'imageinfo',
        'iiprop': 'url|size|mime|extmetadata',
    }, timeout=30)
    response.raise_for_status()
    pages = response.json().get('query', {}).get('pages', [])
    info = next((p['imageinfo'][0] for p in pages if p.get('imageinfo')), None)
    if not info or info.get('mime') != 'image/jpeg':
        raise ValueError('Reviewed Commons asset not available')
    license_name = retriever.get_metadata(info.get('extmetadata', {}), 'LicenseShortName')
    if license_name.strip().lower() not in {'public domain', 'pdm', 'public domain mark 1.0'}:
        raise ValueError('Reviewed asset license needs verification: ' + license_name)
    ident = 'curated-honorius-1883'
    if ident in used:
        return None
    asset = dict(id=ident, provider='Wikimedia', kind='image', title=entry['title'],
                 url=info['url'], source=info['descriptionurl'], artist=entry['artist'],
                 license=license_name, license_url='https://creativecommons.org/publicdomain/mark/1.0/',
                 width=info['width'], height=info['height'])
    path, _ = materialize(asset, assets, retriever.session)
    print('CURATED:', asset['title'], flush=True)
    return dict(asset, local_path=str(path), query=shot['query'], selection_type='curated_requires_review',
                assessment={'contains_people': True, 'reason': 'Named artwork verified by source metadata; nineteenth-century artistic interpretation, not contemporary evidence.'})


# Title words that corroborate a high relevance score (Rome-specific; widen
# for documentaries on other subjects).
TOPIC_TERMS=r'\brom|roman|empire|imperial|ancient|latin|byzant|legion|denarius|solidus|peutinger|hadrian'
ALLOW_AI_GENERATED=False


def metadata_relevant(asset, query):
    # Do not send obviously unrelated stock metadata to the vision model.
    title = str(asset.get('title', '')).lower()
    # AI-generated stock looks fake in a documentary and would need YouTube's
    # synthetic-content disclosure.
    if not ALLOW_AI_GENERATED and re.search(r'\b(ai[- ]generated|generated|midjourney|stable diffusion|dall-?e)\b', title):
        return False
    if asset['provider'] != 'Pixabay':
        return True
    if re.search(r'\b(penguin|penguins|schoolhouse|dam|drought|ornithology)\b', title) and re.search(r'roman|rome|honorius', query.lower()):
        return False
    # Wrong era: medieval reenactments are tagged "reenactment" and "armor" too.
    if re.search(r'\b(medieval|knights?|plate armou?r|chainmail|castle|vikings?|crusaders?|samurai)\b', title) and re.search(r'roman|rome|barbarian|goth|vandal|\bhuns?\b|attila|germanic', query.lower()):
        return False
    if 'honorius' in query.lower():
        return bool(re.search(r'\b(rome|roman|honorius|antiquity)\b', title))
    return True


# Each local vision check takes ~10-15 s; cap them so hopeless searches give up
# quickly instead of checking up to 48 candidates (GILDED_ECHO_MAX_VISION_EVALS, default 16).
# Cached verdicts and deterministic rejections do not count against the cap.
MAX_EVALS_PER_SHOT=16


def pick(shot, key, cache, assets, retriever, used, require_people):
    q=shot['query']; human=shot['human'] or require_people; evals=0
    limit=settings.get().max_vision_evals
    stats=getattr(retriever.evaluator,'stats',None)
    try:
        curated = curated_asset(shot, assets, retriever, used)
        if curated is not None: return curated
    except (requests.RequestException, ValueError, OSError, KeyError) as exc:
        print(f'Curated lookup unavailable: {type(exc).__name__}: {exc}; trying search', flush=True)
    best=None; best_score=-1; fallback=None; fallback_score=-1
    attempted=set()
    for query in query_variants(q,human):
        if evals>=limit: break
        print('Searching:',query,flush=True)
        providers=[('Pixabay video',lambda:pixabay(query,key,cache,True)),('Pixabay image',lambda:pixabay(query,key,cache,False)),('Openverse',lambda:openverse(query,cache)),('Wikimedia',lambda:wiki(query,retriever))]
        candidates=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[(name,pool.submit(fn)) for name,fn in providers]
            for name,future in futures:
                try:
                    found=future.result(); candidates.extend(found)
                    print(f'  {name}: {len(found)} candidates',flush=True)
                except Exception as e:
                    print(f'  {name} unavailable: {type(e).__name__}',flush=True)
        groups={}
        for a in candidates:
            if a['id'] not in used and a['id'] not in attempted and a.get('source') and a.get('url'):
                groups.setdefault((a['provider'],a['kind']),[]).append(a)
        ranked=[]
        for i in range(10):
            for group in groups.values():
                if i<len(group): ranked.append(group[i])
        for asset in ranked[:12]:
            if evals>=limit: break
            if asset['id'] in attempted: continue
            if not metadata_relevant(asset, q):
                print(f'  Metadata rejection: {asset["title"]}', flush=True); continue
            attempted.add(asset['id'])
            try:
                path,poster=materialize(asset,assets,retriever.session)
                if asset['kind']=='video' and duration(path)<shot['frames']/FPS:
                    print(f'  Skip {asset["title"]}: clip too short',flush=True); continue
            except (requests.RequestException,ValueError,OSError,subprocess.CalledProcessError) as e:
                print(f'  Skip {asset["title"]}: {type(e).__name__}: {e}',flush=True); continue
            calls=stats['model_calls'] if stats else 0
            assessment=retriever.evaluator.evaluate(image_path=poster,narration=shot['narration'],search_query=q)
            evals+=stats['model_calls']-calls if stats else 1
            r=assessment.relevance_score; quality=assessment.quality_score
            # gemma3:4b often sets is_texture_or_background on relevant paintings
            # that merely show fabric, and on historical maps and coins. Ignore the
            # flag for people scenes that score well, and for high scores the
            # title corroborates (its scores alone also pass euro coins and
            # modern maps, which the flag was catching).
            corroborated=r>=85 and re.search(TOPIC_TERMS,str(asset.get('title','')).lower())
            texture=assessment.is_texture_or_background and not (corroborated or (assessment.contains_people and r>=70))
            print(f'  {asset["title"]}: relevance={r}, quality={quality}, people={assessment.contains_people}, historical={assessment.is_historically_appropriate}, texture={assessment.is_texture_or_background}{" (ignored)" if assessment.is_texture_or_background and not texture else ""}, cover={assessment.is_book_cover}; {assessment.reason}',flush=True)
            if texture or assessment.is_book_cover or not assessment.is_historically_appropriate: continue
            if human and not assessment.contains_people: continue
            score=.7*r+.3*quality+(10 if asset['kind']=='video' else 0)+(5 if assessment.contains_people else 0)
            candidate=dict(asset,local_path=str(path),assessment=assessment.model_dump(),query=q,selection_type='accepted')
            if r>=65 and quality>=50:
                if score>best_score: best_score=score; best=candidate
                if score>=80: return best
            elif r>=55 and quality>=45 and score>fallback_score:
                fallback_score=score; fallback=dict(candidate,selection_type='fallback_requires_review')
        if best is not None: return best
    if fallback is not None:
        print(f'  REVIEW REQUIRED: {fallback["title"]}',flush=True)
        return fallback
    raise RuntimeError(f'No approved asset for {q!r} (human required={human}). See candidate diagnostics; no unrelated filler inserted.')


def scenes_from_storyboard(data):
    if isinstance(data,list): return data
    if 'scenes' in data: return data['scenes']
    if 'chapters' in data: return [s for c in data['chapters'] for s in c.get('scenes',[])]
    raise ValueError('Unknown storyboard schema: expected scenes or chapters[].scenes')


def plan_shots(storyboard,root,total_frames):
    scenes=scenes_from_storyboard(json.loads(storyboard.read_text()))
    audio=sorted((root/'audio').glob('scene_*.wav'))
    if len(audio)!=len(scenes): raise ValueError(f'Storyboard has {len(scenes)} scenes but {len(audio)} audio files; cannot align reliably')
    plan=[]; elapsed=0.; previous=0
    for scene,wav in zip(scenes,audio):
        elapsed+=duration(wav); end=min(total_frames,round(elapsed*FPS)); frames=end-previous
        if frames<=0: break
        shots=scene.get('shots') or scene.get('visual_shots') or []
        if not shots: raise ValueError(f'No shots in scene {wav.name}; unsupported storyboard schema')
        narration=scene.get('narration') or scene.get('text') or scene.get('voiceover') or ''
        if not isinstance(narration,str): narration=str(narration)
        # Use complete scene timing even if preview ends midway.
        scene_frames=max(frames,round(elapsed*FPS)-previous)
        base,rem=divmod(scene_frames,len(shots)); remaining=frames
        for shot in shots:
            i=len(plan); count=min(remaining,base+(rem>0)); rem=max(0,rem-1)
            if count<=0: break
            query=shot.get('search_query') or shot.get('query') or shot.get('visual_query') or shot.get('description')
            if not isinstance(query,str) or not query.strip(): raise ValueError(f'Missing search query in scene {wav.name}')
            typ=str(shot.get('visual_type','')).lower()
            human=bool(re.search(r'person|people|human|character|soldier|citizen|crowd|reenact|portrait',typ+' '+query.lower())) and not bool(re.search(r'\b(map|coin|bust|statue|ruins)\b',query.lower()))
            plan.append(dict(index=i,query=query,narration=narration,frames=count,human=human)); remaining-=count
        previous=end
        if end>=total_frames: break
    if previous<total_frames-2: raise ValueError('Scene audio is shorter than requested output; inspect alignment')
    return plan


def render_shot(asset,frames,destination,index):
    path=Path(asset['local_path']).resolve()
    if asset['kind']=='video':
        vf=f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1,format=yuv420p'
        inputs=['-stream_loop','-1','-i',path]
    else:
        prepared=destination.with_suffix('.jpg')
        with Image.open(path) as im:
            ImageOps.fit(ImageOps.exif_transpose(im).convert('RGB'),(W*2,H*2),Image.Resampling.LANCZOS).save(prepared,quality=95)
        zoom=f'1+0.05*on/{max(frames-1,1)}' if index%2==0 else f'1.05-0.05*on/{max(frames-1,1)}'
        vf=f"zoompan=z='{zoom}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={frames}:s={W}x{H}:fps={FPS},setsar=1,format=yuv420p"
        inputs=['-i',prepared]
    run('ffmpeg','-v','error','-y',*inputs,'-vf',vf,'-frames:v',frames,'-an','-c:v','libx264','-preset','fast','-crf','19','-threads','4',destination)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path('output/productions/why-the-roman-empire-really-fell'))
    parser.add_argument('--storyboard',type=Path,default=Path('output/storyboards/why-the-roman-empire-really-fell.json'))
    parser.add_argument('--seconds',type=float,default=30)
    parser.add_argument('--contact',required=True)
    parser.add_argument('--plan-only',action='store_true')
    parser.add_argument('--human-first',action='store_true',help='Replace selected artifact shots with relevant human-centered alternatives')
    parser.add_argument('--keep-going',action='store_true',help='Skip unresolved shots, finish the rest, then list them all in unresolved_shots.json')
    parser.add_argument('--fill-gaps',action='store_true',help="Reuse the previous shot's visual for unresolved shots (flagged for review) so the video always completes")
    args=parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds<=0: parser.error('Seconds must be positive')
    root=args.root.resolve(); work=root/'cinematic_v2'; work.mkdir(parents=True,exist_ok=True)
    for name in ('api_cache','assets'): (work/name).mkdir(exist_ok=True)
    source=root/'mixed.mp4'; captions=root/'documentary.srt'
    if not source.is_file() or not captions.is_file(): raise SystemExit('Missing mixed.mp4 or documentary.srt')
    if not re.search(r'\d\d:\d\d:\d\d,\d+\s*-->',captions.read_text(encoding='utf-8-sig')): raise SystemExit('No valid SRT timestamps')
    total_frames=math.floor(min(args.seconds,duration(source))*FPS)
    plan=plan_shots(args.storyboard,root,total_frames)
    if args.human_first:
        for shot in plan:
            if re.search(r'\bhonorius\b',shot['query'],re.I) and re.search(r'\bcoin\b',shot['query'],re.I):
                shot.update(query='Emperor Honorius historical painting',human=True)
    plan_file=work/'shot_plan.json'; save_json(plan_file,plan)
    print(f'Planned {len(plan)} shots; {sum(s["frames"] for s in plan)/FPS:.2f} seconds',flush=True)
    if args.plan_only: return
    filters=media_process.check_output(['ffmpeg','-hide_banner','-filters'],text=True,stderr=subprocess.STDOUT)
    if not any(' subtitles ' in line for line in filters.splitlines()): raise SystemExit('FFmpeg subtitles filter missing: install ffmpeg-full and update PATH')
    from src.image_retriever import HistoricalImageRetriever
    retriever=HistoricalImageRetriever(cache_dir=work/'assets',contact=args.contact)
    key=key_from_env()
    if not key: print('No Pixabay key; using public providers only')
    manifest=work/'credits.json'; previous=json.loads(manifest.read_text()) if manifest.exists() else []
    previous={a['shot_key']:a for a in previous}; selected=[]; used=set(); people=0; unresolved=[]
    for shot in plan:
        ident=hashlib.sha256(json.dumps(shot,sort_keys=True).encode()).hexdigest()
        asset=previous.get(ident)
        if not asset or not Path(asset['local_path']).is_file() or asset['id'] in used:
            print(f"SHOT {shot['index']+1}/{len(plan)}",flush=True)
            try:
                asset=pick(shot,key,work/'api_cache',work/'assets',retriever,used,False)
            except RuntimeError as exc:
                if args.fill_gaps and selected:
                    # Hold the previous shot's visual (opposite zoom direction);
                    # the cached entry means later runs won't search again.
                    prior=selected[-1]
                    print(f'GAP FILLED with previous visual: {exc}',flush=True)
                    asset=dict(prior,id=prior['id'].split('#')[0]+f"#reuse{shot['index']}",query=shot['query'],selection_type='reused_previous_requires_review')
                elif args.keep_going:
                    print(f'UNRESOLVED: {exc}',flush=True); unresolved.append(shot); continue
                else:
                    save_json(work/'unresolved_shot.json', shot)
                    raise SystemExit(f'{exc}\nSaved unresolved_shot.json; previous selections retained.') from None
        asset=dict(asset,shot_key=ident,shot_index=shot['index'],frames=shot['frames'],modifications='Cropped, animated or trimmed; narration and subtitles added')
        used.add(asset['id']); selected.append(asset); previous[ident]=asset
        save_json(manifest,list(previous.values()))
        people+=bool(asset['assessment']['contains_people'])
        destination=work/f"shot_{shot['index']:04d}_{ident[:8]}.mp4"
        # Re-render only when the asset changed; the marker records which asset
        # the file was rendered from.
        marker=destination.with_suffix('.asset')
        if not (destination.is_file() and marker.is_file() and marker.read_text()==asset['id']):
            marker.unlink(missing_ok=True)
            render_shot(asset,shot['frames'],destination,shot['index'])
            marker.write_text(asset['id'])
    if unresolved:
        save_json(work/'unresolved_shots.json',unresolved)
        raise SystemExit(f'{len(unresolved)} of {len(plan)} shots unresolved (see unresolved_shots.json); all other selections are saved. Adjust those queries and rerun.')
    names=[f"shot_{s['index']:04d}_{hashlib.sha256(json.dumps(s,sort_keys=True).encode()).hexdigest()[:8]}.mp4" for s in plan]
    (work/'concat.txt').write_text(''.join(f"file '{n}'\n" for n in names))
    run('ffmpeg','-v','error','-y','-f','concat','-safe','0','-i','concat.txt','-c','copy','visuals.mp4',cwd=work)
    shutil.copyfile(captions,work/'captions.srt')
    style='FontName=Arial,FontSize=20,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=24,MarginL=30,MarginR=30'
    output=root/'cinematic_v2.mp4'
    run('ffmpeg','-v','error','-y','-i','visuals.mp4','-i',source,'-map','0:v:0','-map','1:a:0','-vf',f"subtitles=filename=captions.srt:force_style='{style}'",'-t',str(sum(s['frames'] for s in plan)/FPS),'-c:v','libx264','-preset','fast','-crf','18','-threads','4','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',output,cwd=work)
    save_json(work/'final_credits.json',selected)
    print(f'Finished: {output}\nHuman shots: {people}/{len(plan)}; moving video shots: {sum(a["kind"]=="video" for a in selected)}/{len(plan)}')
    if any(a.get('selection_type') in {'fallback_requires_review','curated_requires_review'} for a in selected): print('EDITORIAL WARNING: fallback assets require manual review; see final_credits.json.')
    reused=[a['shot_index']+1 for a in selected if a.get('selection_type')=='reused_previous_requires_review']
    if reused: print(f'EDITORIAL WARNING: shots {reused} reuse the previous visual; review before publishing.')
    if not people: print('EDITORIAL WARNING: no people found. Review before publishing.')
    if not any(a['kind']=='video' for a in selected): print('EDITORIAL WARNING: no moving footage found. Review before publishing.')


if __name__=='__main__': main()

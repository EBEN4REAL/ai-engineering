"""Deterministic editorial music planning; no inference, audio or model imports."""
import hashlib
import json
import math
import random
import re

MOODS=('hook','curious','build','crisis','struggle','somber','resolve')
STYLES=('cinematic','investigative','reflective','uplifting','ambient')
# Literal signals guide an editable arrangement, never historical/factual claims.
SIGNALS={
    'somber':{'death','died','victims','loss','tragedy','mourning','aftermath','memorial'},
    'crisis':{'crisis','crash','collapse','bankrupt','disaster','war','attack','panic'},
    'struggle':{'struggle','challenges','competition','rivalry','decline','resistance','failure'},
    'resolve':{'recovery','rebuilding','lessons','legacy','future','conclusion','hope','resilience'},
    'build':{'growth','rise','expansion','boom','innovation','breakthrough','success','launch'},
    'curious':{'origins','discovery','questions','invention','research','mystery','investigation'},
}


def enabled(script):
    """Generate by default; preserve explicit silence and imported-track choices."""
    return script.get('score') is not False and ('score' in script or not script.get('music'))


def validate(script):
    volume=script.get('music_volume',0.32)
    if type(volume) not in (int,float) or not math.isfinite(volume) or not 0<=volume<=1:
        raise ValueError('music_volume must be between 0 and 1')
    value=script.get('score',{})
    if value is False:return
    if value is True:value={}
    if not isinstance(value,dict):raise ValueError('score must be an object, true or false')
    if set(value)-{'moods','style','tempo','seed','variation','energy'}:
        raise ValueError('unknown score option; see docs/BACKGROUND_MUSIC.md')
    if value.get('style','auto') not in ('auto',*STYLES):raise ValueError('unknown score.style')
    for name,lower,upper in (('tempo',40,160),('energy',0.1,1.0)):
        if name in value and (type(value[name]) not in (int,float) or not math.isfinite(value[name]) or not lower<=value[name]<=upper):
            raise ValueError(f'score.{name} must be between {lower} and {upper}')
    for name in ('seed','variation'):
        if name in value and (type(value[name]) is not int or not 0<=value[name]<=2**32-1):
            raise ValueError(f'score.{name} must be an integer from 0 to {2**32-1}')
    moods=value.get('moods')
    if moods is not None and (not isinstance(moods,list) or len(moods)!=len(script['chapters']) or any(m not in MOODS for m in moods)):
        raise ValueError('score.moods requires one supported mood per chapter')
    for chapter in script['chapters']:
        if 'music_mood' in chapter and chapter['music_mood'] not in MOODS:raise ValueError('unknown chapter music_mood')


def _words(text):return set(re.findall(r"[a-z]+",text.casefold()))


def _mood(title,text,fallback):
    # Chapter titles take precedence over background/context in the narration.
    for words in (_words(title),_words(text)):
        scored=[(len(words&terms),mood) for mood,terms in SIGNALS.items()]
        best=max(scored,key=lambda row:row[0])
        if best[0]:return best[1],'literal chapter title/narration signals'
    return fallback,'narrative position fallback; editorial review required'


def plan(script):
    validate(script)
    if not enabled(script):return None
    config=script.get('score') or {}
    if config is True:config={}
    chapters=[{'title':c.get('title',''),'text':' '.join(b['text'] for b in c['beats'])} for c in script['chapters']]
    content={'title':script['title'],'summary':script.get('summary',''),'chapters':chapters}
    content_sha=hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    seed_material=[content_sha,config.get('seed',0),config.get('variation',0)]
    seed=int.from_bytes(hashlib.sha256(json.dumps(seed_material).encode()).digest()[:8],'big')
    rng=random.Random(seed)
    style=config.get('style','auto')
    if style=='auto':
        words=_words(content['title']+' '+content['summary']+' '+' '.join(c['title'] for c in chapters))
        if words&{'memorial','tragedy','loss','aftermath'}:style='reflective'
        elif words&{'science','space','nature','ocean','universe','wildlife'}:style='ambient'
        elif words&{'technology','nokia','business','finance','financial','bank','investigation','mystery'}:style='investigative'
        elif words&{'hope','recovery','discovery','achievement','celebration'}:style='uplifting'
        else:style='cinematic'
    base=config.get('tempo',{'cinematic':76,'investigative':80,'reflective':62,'uplifting':94,'ambient':58}[style]+rng.randint(-4,4))
    energy=config.get('energy',0.65)
    sections=[]
    for n,(chapter,source) in enumerate(zip(chapters,script['chapters'])):
        fallback='hook' if n==0 else 'resolve' if n==len(chapters)-1 else 'curious'
        mood,reason=_mood(chapter['title'],chapter['text'],fallback)
        if config.get('moods') is not None:mood,reason=config['moods'][n],'explicit score.moods'
        if source.get('music_mood'):mood,reason=source['music_mood'],'explicit chapter music_mood'
        offset={'hook':3,'curious':-2,'build':4,'crisis':6,'struggle':2,'somber':-9,'resolve':0}[mood]
        sections.append({'chapter':n,'mood':mood,'reason':reason,
            'tempo':base if 'tempo' in config else max(40,min(160,base+offset)),
            'energy':round(energy*{'somber':0.55,'curious':0.75,'resolve':0.85}.get(mood,1.0),3)})
    return {'schema_version':1,'content_sha256':content_sha,'seed':seed,'requested_seed':config.get('seed'),
        'variation':config.get('variation',0),'style':style,'transpose_semitones':rng.choice([-3,-2,0,2,3,5]),
        'tempo':base,'sections':sections,'selection_method':'deterministic editable editorial rules; no AI inference',
        'review_required':True}

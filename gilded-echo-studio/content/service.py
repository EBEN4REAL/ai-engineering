"""Local inventory shares transactional tenant/workspace authority with productions."""
import datetime as dt
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
import uuid

from compliance.provenance import atomic_json,checksum,digest
from compliance.registry import ComplianceStop
from content import calendar,packages
from production.contracts import AuthorizationError,Conflict
from production.tenancy import TenantAccess,audit


class ContentService:
    def __init__(self,jobs,control=None):
        self.jobs=jobs;self.control=control;self.access=TenantAccess(jobs)
        with jobs.connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS content_productions(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workspace TEXT NOT NULL,
              source_key TEXT NOT NULL,source_private TEXT NOT NULL,script TEXT NOT NULL,updated REAL NOT NULL,UNIQUE(tenant,workspace,source_key));
            CREATE TABLE IF NOT EXISTS content_items(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workspace TEXT NOT NULL,production TEXT NOT NULL,
              item_key TEXT NOT NULL,parent TEXT,kind TEXT NOT NULL,title TEXT NOT NULL,fingerprint TEXT NOT NULL,payload TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'draft',quality REAL NOT NULL DEFAULT 0,evergreen INTEGER NOT NULL DEFAULT 0,
              review TEXT,created REAL NOT NULL,updated REAL NOT NULL,UNIQUE(tenant,production,item_key));
            CREATE TABLE IF NOT EXISTS content_channels(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workspace TEXT NOT NULL,
              profile TEXT NOT NULL,revision TEXT NOT NULL,created REAL NOT NULL,UNIQUE(tenant,workspace,revision));
            CREATE TABLE IF NOT EXISTS content_slots(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workspace TEXT NOT NULL,
              channel TEXT NOT NULL,content TEXT NOT NULL,fingerprint TEXT NOT NULL,utc TEXT NOT NULL,local TEXT NOT NULL,
              kind TEXT NOT NULL,title TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS content_slot_occupied ON content_slots(channel,utc) WHERE status!='cancelled';
            CREATE UNIQUE INDEX IF NOT EXISTS content_once_scheduled ON content_slots(channel,content) WHERE status!='cancelled';
            CREATE TABLE IF NOT EXISTS content_publications(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workspace TEXT NOT NULL,
              channel TEXT NOT NULL,content TEXT NOT NULL,fingerprint TEXT NOT NULL,channel_revision TEXT NOT NULL,
              state TEXT NOT NULL,approval TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,next_attempt REAL NOT NULL DEFAULT 0,
              remote_id TEXT,remote_url TEXT,error TEXT,claim TEXT,created REAL NOT NULL,updated REAL NOT NULL,
              UNIQUE(tenant,channel,content,fingerprint));
            CREATE TABLE IF NOT EXISTS content_publication_events(id INTEGER PRIMARY KEY,publication TEXT NOT NULL,tenant TEXT NOT NULL,
              created REAL NOT NULL,kind TEXT NOT NULL,details TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS content_backlog ON content_items(tenant,workspace,status,quality);
            ''')

    def _item(self,db,principal,key,action='production:read'):
        row=db.execute('SELECT * FROM content_items WHERE id=? AND tenant=?',(key,principal.tenant_id)).fetchone()
        if not row:raise KeyError('content not found')
        self.access.require(principal,row['workspace'],action,db)
        return dict(row)

    def _channel(self,db,principal,key,action='production:read'):
        row=db.execute('SELECT * FROM content_channels WHERE id=? AND tenant=?',(key,principal.tenant_id)).fetchone()
        if not row:raise KeyError('channel not found')
        self.access.require(principal,row['workspace'],action,db)
        return dict(row)

    @staticmethod
    def public_item(row):
        return {k:row[k] for k in ('id','workspace','production','parent','kind','title','fingerprint','status','quality','evergreen','created','updated')}|{'package':json.loads(row['payload']),'editorial_review':json.loads(row['review']) if row.get('review') else None}

    def ingest_local(self,principal,workspace,script,root):
        """Trusted owner CLI intake. SaaS requests must use admitted job artifacts."""
        self.access.require(principal,workspace,'project:write')
        principal.require('platform:admin')
        root=Path(root).resolve()
        if not root.is_dir() or root.stat().st_uid!=os.geteuid():raise PermissionError('owner-only local intake required')
        catalog=packages.write(script,root)
        return self._ingest(principal,workspace,'local:'+str(root),{'kind':'local','root':str(root)},script,catalog)

    def ingest_job(self,principal,job_id):
        if not self.control:raise ValueError('job artifact/control adapter required')
        job=self.control.retrieve(principal,job_id)
        workspace=job['workspace']
        self.access.require(principal,workspace,'project:write')
        records=self.control.artifacts.list(principal.tenant_id,job_id)
        manifest=next((r for r in records if r['name']=='production/publishing_manifest.json'),None)
        if not manifest:raise ValueError('run the production package stage before indexing this job')
        with tempfile.TemporaryDirectory(prefix='gilded-content-index-') as temporary:
            path=Path(temporary)/'manifest.json'
            self.control.artifacts.materialize(manifest['id'],principal.tenant_id,job_id,path)
            catalog=json.loads(path.read_text())
        return self._ingest(principal,workspace,'job:'+job_id,{'kind':'job','job_id':job_id},job['configuration']['script'],catalog)

    def _ingest(self,principal,workspace,source_key,source,script,catalog):
        now=time.time();ids={}
        with self.jobs.transaction() as db:
            self.access.require(principal,workspace,'project:write',db)
            prior=db.execute('SELECT id FROM content_productions WHERE tenant=? AND workspace=? AND source_key=?',(principal.tenant_id,workspace,source_key)).fetchone()
            production=prior['id'] if prior else uuid.uuid4().hex
            db.execute('INSERT INTO content_productions VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET script=excluded.script,updated=excluded.updated',
                (production,principal.tenant_id,workspace,source_key,json.dumps(source),json.dumps(script),now))
            for item in catalog['items']:
                old=db.execute('SELECT * FROM content_items WHERE tenant=? AND production=? AND item_key=?',(principal.tenant_id,production,item['key'])).fetchone()
                key=old['id'] if old else uuid.uuid4().hex;ids[item['key']]=key
                parent=ids.get(item['parent_key'])
                changed=old and (old['fingerprint']!=item['fingerprint'] or old['status']=='archived')
                status='draft' if not old or changed else old['status']
                db.execute('INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET parent=excluded.parent,kind=excluded.kind,title=excluded.title,fingerprint=excluded.fingerprint,payload=excluded.payload,status=excluded.status,review=excluded.review,updated=excluded.updated',
                    (key,principal.tenant_id,workspace,production,item['key'],parent,item['kind'],item['title'],item['fingerprint'],json.dumps(item),status,
                     old['quality'] if old else 0,old['evergreen'] if old else 0,None if changed or not old else old['review'],old['created'] if old else now,now))
                if changed:
                    db.execute("UPDATE content_slots SET status='cancelled' WHERE content=? AND status!='published'",(key,))
                    db.execute("UPDATE content_publications SET state='needs_review',updated=? WHERE content=? AND state IN ('ready','retry')",(now,key))
            # Removed Shorts remain auditable but cannot remain in a future calendar.
            for old in db.execute('SELECT id,item_key FROM content_items WHERE tenant=? AND production=?',(principal.tenant_id,production)).fetchall():
                if old['item_key'] not in ids:
                    db.execute("UPDATE content_items SET status='archived',updated=? WHERE id=?",(now,old['id']))
                    db.execute("UPDATE content_slots SET status='cancelled' WHERE content=? AND status!='published'",(old['id'],))
                    db.execute("UPDATE content_publications SET state='needs_review' WHERE content=? AND state IN ('ready','retry')",(old['id'],))
            audit(db,principal.tenant_id,principal.subject,'content.indexed',{'production':production,'items':len(ids)})
        return {'production_id':production,'content_ids':ids,'duplicates':catalog.get('exact_duplicates',[]),
                'overlapping_short_selections':catalog.get('overlapping_short_selections',[]),'generated_shorts':len(ids)-1,'target_shorts':catalog.get('target_shorts',5)}

    def inventory(self,principal,workspace,status=None):
        with self.jobs.connection() as db:
            self.access.require(principal,workspace,'production:read',db)
            rows=db.execute('SELECT * FROM content_items WHERE tenant=? AND workspace=? ORDER BY quality DESC,created,id',(principal.tenant_id,workspace)).fetchall()
            items=[self.public_item(dict(r)) for r in rows if status is None or r['status']==status]
            seen={}
            for item in items:
                sha=item['package']['master'].get('sha256')
                if sha:seen.setdefault(sha,[]).append(item['id'])
            return {'items':items,'exact_duplicates':[v for v in seen.values() if len(v)>1]}

    def _source(self,db,principal,item):
        row=db.execute('SELECT * FROM content_productions WHERE id=? AND tenant=?',(item['production'],principal.tenant_id)).fetchone()
        if not row:raise KeyError('production source not found')
        return json.loads(row['source_private']),json.loads(row['script'])

    def check_source(self,principal,item):
        """Revalidate exact bytes and fresh compliance at approval, export and dispatch."""
        with self.jobs.connection() as db:source,script=self._source(db,principal,item)
        payload=json.loads(item['payload'])
        if source['kind']=='job':
            if not self.control:raise ValueError('control adapter required')
            job=self.control._job(principal,source['job_id'])
            if job['state']!='completed':raise ComplianceStop('production final approval is incomplete')
            self.control.publication_gate(job)
            rows={r['name']:r for r in self.control.artifacts.list(principal.tenant_id,job['id'])}
            for record in [payload['master'],*payload['covers'],*payload['subtitles']]:
                row=rows.get('production/'+record['path'])
                if not row or row['sha256']!=record.get('sha256') or row['kind']!='deliverable':raise ComplianceStop('indexed artifact changed or is not a deliverable')
        else:
            from compliance.reports import build_safe
            root=Path(source['root'])
            current_script=root/'script.json'
            if current_script.is_file() and digest(json.loads(current_script.read_text()))!=digest(script):raise Conflict('authoring script changed; reindex and review')
            report=build_safe(script,root)
            if not report.get('publication_allowed'):raise ComplianceStop('commercial compliance remains unresolved; see the production report')
            current=packages.inspect(script,root)
            fresh=next((i for i in current['items'] if i['key']==payload['key']),None)
            if not fresh or fresh['fingerprint']!=item['fingerprint']:raise Conflict('content changed; reindex and review the current version')
        return source,script

    def review(self,principal,key,*,quality,evergreen,hook='',context='',conclusion='',watermark_free=False,reason,approved=False):
        if type(quality) not in (int,float) or not math.isfinite(quality) or not 0<=quality<=100 or type(evergreen) is not bool or type(approved) is not bool or type(watermark_free) is not bool or not isinstance(reason,str) or not reason or len(reason)>2000:
            raise ValueError('bounded quality, evergreen flag and reason required')
        with self.jobs.connection() as db:item=self._item(db,principal,key,'production:approve')
        payload=json.loads(item['payload'])
        if approved:
            if not watermark_free:raise ValueError('inspect the original watermark-free master before approval')
            unresolved=[c for c in payload['concerns'] if not c.startswith('Standalone hook')]
            if unresolved:raise ValueError('package incomplete: '+'; '.join(unresolved))
            if item['kind']=='short' and not all(isinstance(s,str) and 5<=len(s)<=2000 for s in (hook,context,conclusion)):
                raise ValueError('Short approval requires an independent hook, context and satisfying conclusion')
            self.check_source(principal,item)
        review={'actor':principal.subject,'reason':reason,'hook':hook,'context':context,'conclusion':conclusion,
                'watermark_free':bool(watermark_free),'fingerprint':item['fingerprint'],'at':time.time(),'approved':bool(approved)}
        from production.security import reject_secrets
        reject_secrets(review)
        with self.jobs.transaction() as db:
            current=self._item(db,principal,key,'production:approve')
            if current['fingerprint']!=item['fingerprint']:raise Conflict('content changed during review')
            db.execute('UPDATE content_items SET status=?,quality=?,evergreen=?,review=?,updated=? WHERE id=?',
                ('approved' if approved else 'draft',quality,int(evergreen),json.dumps(review),time.time(),key))
            if not approved:
                db.execute("UPDATE content_slots SET status='cancelled' WHERE content=? AND status!='published'",(key,))
                db.execute("UPDATE content_publications SET state='needs_review' WHERE content=? AND state IN ('ready','retry')",(key,))
            audit(db,principal.tenant_id,principal.subject,'content.reviewed',{'content':key,'approved':bool(approved),'fingerprint':item['fingerprint']})
        return {'id':key,'status':'approved' if approved else 'draft'}

    def channel(self,principal,workspace,profile,key=None):
        profile=calendar.validate_profile(profile);revision=digest(profile)
        with self.jobs.transaction() as db:
            self.access.require(principal,workspace,'project:write',db)
            if key:
                old=self._channel(db,principal,key,'project:write')
                if old['workspace']!=workspace:raise AuthorizationError('workspace mismatch')
                db.execute('UPDATE content_channels SET profile=?,revision=? WHERE id=?',(json.dumps(profile),revision,key))
                if old['revision']!=revision:
                    db.execute("UPDATE content_slots SET status='cancelled' WHERE channel=? AND status!='published'",(key,))
                    db.execute("UPDATE content_publications SET state='needs_review' WHERE channel=? AND state IN ('ready','retry')",(key,))
            else:
                old=db.execute('SELECT id FROM content_channels WHERE tenant=? AND workspace=? AND revision=?',(principal.tenant_id,workspace,revision)).fetchone()
                key=old['id'] if old else uuid.uuid4().hex
                db.execute('INSERT OR IGNORE INTO content_channels VALUES(?,?,?,?,?,?)',(key,principal.tenant_id,workspace,json.dumps(profile),revision,time.time()))
            audit(db,principal.tenant_id,principal.subject,'content.channel_configured',{'channel':key,'revision':revision})
        return {'id':key,'profile':profile,'revision':revision}

    def channels(self,principal,workspace):
        with self.jobs.connection() as db:
            self.access.require(principal,workspace,'production:read',db)
            return [{'id':r['id'],'profile':json.loads(r['profile']),'revision':r['revision']} for r in db.execute('SELECT * FROM content_channels WHERE tenant=? AND workspace=?',(principal.tenant_id,workspace))]

    def plan(self,principal,channel,date,period='week',*,commit=False,include_drafts=False,now=None):
        if commit and include_drafts:raise ValueError('draft calendars are previews only')
        start,end=calendar.period(date,period);now=now or dt.datetime.now(dt.timezone.utc)
        if now.tzinfo is None:raise ValueError('aware scheduling clock required')
        with self.jobs.transaction() as db:
            channel_row=self._channel(db,principal,channel,'project:write' if commit else 'production:read')
            profile=json.loads(channel_row['profile']);available,skipped=calendar.slots(profile,start,end)
            if not profile.get('enabled',True):available=[]
            rows=[dict(r) for r in db.execute('SELECT * FROM content_items WHERE tenant=? AND workspace=? AND status IN (?,?)',
                (principal.tenant_id,channel_row['workspace'],'approved','draft' if include_drafts else 'approved'))]
            reserved=[dict(r) for r in db.execute("SELECT * FROM content_slots WHERE tenant=? AND channel=? AND status!='cancelled'",(principal.tenant_id,channel))]
            published={r['content'] for r in db.execute("SELECT content FROM content_publications WHERE tenant=? AND channel=? AND state IN ('published','reported_published')",(principal.tenant_id,channel))}
            used={r['content'] for r in reserved}|published;occupied={r['utc'] for r in reserved};daily={};weekly={};siblings={}
            used_hashes={json.loads(r['payload'])['master'].get('sha256') for r in rows if r['id'] in used}
            for row in reserved:
                day=dt.datetime.fromisoformat(row['local']).date();week=day.isocalendar()[:2]
                daily[(day.isoformat(),row['kind'])]=daily.get((day.isoformat(),row['kind']),0)+1
                weekly[(tuple(week),row['kind'])]=weekly.get((tuple(week),row['kind']),0)+1
                item=next((r for r in rows if r['id']==row['content']),None)
                if item and item['kind']=='short':siblings[(day.isoformat(),item['parent'] or item['id'])]=siblings.get((day.isoformat(),item['parent'] or item['id']),0)+1
            def priority(row):
                age=(now.timestamp()-row['created'])/86400
                boost=profile.get('evergreen_boost',5) if row['evergreen'] and age>=profile.get('evergreen_after_days',30) else 0
                return (-(row['quality']+boost),row['created'],row['id'])
            rows.sort(key=priority);result=[r for r in reserved if start<=dt.datetime.fromisoformat(r['local']).date()<end]
            for slot in available:
                if dt.datetime.fromisoformat(slot['utc'])<=now or slot['utc'] in occupied:continue
                rule=profile['rules'][slot['kind']];week_key=(tuple(slot['week']),slot['kind']);day_key=(slot['date'],slot['kind'])
                if weekly.get(week_key,0)>=rule['weekly_max'] or daily.get(day_key,0)>=rule['daily_max']:continue
                candidates=[r for r in rows if r['id'] not in used and r['kind']==slot['kind'] and any(m['platform']==profile['platform'] for m in json.loads(r['payload'])['platforms'].values())]
                candidates=[r for r in candidates if not json.loads(r['payload'])['master'].get('sha256') or json.loads(r['payload'])['master']['sha256'] not in used_hashes]
                candidates=[r for r in candidates if r['kind']!='short' or siblings.get((slot['date'],r['parent'] or r['id']),0)<profile.get('max_siblings_per_day',1)]
                if not candidates:continue
                item=candidates[0];key=uuid.uuid4().hex
                row={'id':key,'content':item['id'],'fingerprint':item['fingerprint'],'utc':slot['utc'],'local':slot['local'],
                    'kind':item['kind'],'title':item['title'],'status':'scheduled' if commit else 'proposal'}
                if commit:
                    db.execute('INSERT INTO content_slots VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(key,principal.tenant_id,channel_row['workspace'],channel,item['id'],item['fingerprint'],slot['utc'],slot['local'],item['kind'],item['title'],'scheduled',time.time()))
                result.append(row);used.add(item['id']);occupied.add(slot['utc']);daily[day_key]=daily.get(day_key,0)+1;weekly[week_key]=weekly.get(week_key,0)+1
                used_hashes.add(json.loads(item['payload'])['master'].get('sha256'))
                family=item['parent'] or item['id']
                if item['kind']=='short':siblings[(slot['date'],family)]=siblings.get((slot['date'],family),0)+1
            if commit:audit(db,principal.tenant_id,principal.subject,'content.calendar_reserved',{'channel':channel,'start':str(start),'end':str(end),'slots':len(result)})
            remaining=[r['id'] for r in rows if r['id'] not in used]
        return {'channel':channel,'timezone':profile.get('timezone','Africa/Lagos'),'start':str(start),'end_exclusive':str(end),
            'rows':sorted(result,key=lambda r:r['utc']),'remaining_backlog':remaining,'skipped_dst_gaps':skipped,
            'notes':['Proposal only; scheduled slots never publish automatically.','25 new Shorts/week exceed the example 14 YouTube slots/week; excess stays in backlog.','Published evergreen items require a new reviewed edition/promotion; this planner does not silently repost.']}

    def cancel_slot(self,principal,key,reason):
        if not reason:raise ValueError('audit reason required')
        with self.jobs.transaction() as db:
            row=db.execute('SELECT * FROM content_slots WHERE id=? AND tenant=?',(key,principal.tenant_id)).fetchone()
            if not row:raise KeyError('calendar entry not found')
            self.access.require(principal,row['workspace'],'project:write',db)
            if row['status']=='published':raise Conflict('published history cannot be cancelled')
            db.execute("UPDATE content_slots SET status='cancelled' WHERE id=?",(key,))
            db.execute("UPDATE content_publications SET state='needs_review' WHERE tenant=? AND channel=? AND content=? AND state IN ('ready','retry')",(principal.tenant_id,row['channel'],row['content']))
            audit(db,principal.tenant_id,principal.subject,'content.slot_cancelled',{'slot':key,'reason':reason})

    def export(self,principal,key,destination):
        with self.jobs.connection() as db:item=self._item(db,principal,key,'artifact:read')
        if item['status']!='approved':raise Conflict('current content editorial approval required')
        source,script=self.check_source(principal,item);payload=json.loads(item['payload'])
        destination=Path(destination)
        if destination.exists():raise FileExistsError('use a new bundle directory')
        destination.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent,prefix='gilded-package-') as tmp:
            folder=Path(tmp)/'bundle';folder.mkdir(mode=0o700)
            records=[payload['master'],*payload['covers'],*payload['subtitles'],*payload['reports']]
            for record in records:
                name=record['path'];target=packages.confined(folder,name);target.parent.mkdir(parents=True,exist_ok=True)
                if source['kind']=='local':
                    origin=packages.confined(source['root'],name)
                    if not origin.is_file():
                        if name in ('compliance_report.json','compliance_report.md','content_provenance.json','cost_report.json'):raise ValueError('required report missing: '+name)
                        continue
                    shutil.copyfile(origin,target)
                else:
                    rows={r['name']:r for r in self.control.artifacts.list(principal.tenant_id,source['job_id'])}
                    row=rows.get('production/'+name)
                    if not row:continue
                    self.control.artifact_access(principal,source['job_id'],row['id'])
                    self.control.artifacts.materialize(row['id'],principal.tenant_id,source['job_id'],target)
                if record.get('sha256') and checksum(target)!=record['sha256']:raise Conflict('asset changed while preparing bundle')
            for target,metadata in payload['platforms'].items():
                atomic_json(folder/'platforms'/target/'metadata.json',metadata)
                (folder/'platforms'/target/'UPLOAD.md').write_text(packages.upload_text(payload,metadata))
            atomic_json(folder/'publishing_metadata.json',dict(content_id=key,parent_documentary=item['parent'],
                fingerprint=item['fingerprint'],master=payload['master'],platforms=payload['platforms'],published=False,
                editorial_review=json.loads(item['review']) if item.get('review') else None,
                notes=['One shared master per content item; upload requires destination authorization, final approval and verification.']))
            # Recheck approval/revision and compliance after copying, before exposing the complete bundle.
            self.check_source(principal,item)
            with self.jobs.transaction() as db:
                current=self._item(db,principal,key,'artifact:read')
                if current['status']!='approved' or current['fingerprint']!=item['fingerprint']:raise Conflict('approval changed during export')
                if destination.exists():raise FileExistsError('bundle destination already exists')
                folder.rename(destination)
                audit(db,principal.tenant_id,principal.subject,'content.package_exported',{'content':key,'fingerprint':item['fingerprint']})
        return {'content_id':key,'bundle':str(destination),'video_copies':1,'new_video_encodes':0,'ai_calls':0,'published':False}

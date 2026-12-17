"""Deterministic local calendar planning; UTC storage and IANA time zones."""
import calendar
import datetime as dt
import math
from zoneinfo import ZoneInfo


def validate_profile(profile):
    from production.security import reject_secrets
    reject_secrets(profile)
    if set(profile)-{'name','platform','timezone','account_reference','rules','evergreen_boost','evergreen_after_days','max_siblings_per_day','enabled'}:
        raise ValueError('unknown channel setting')
    if profile.get('platform') not in ('youtube','facebook','instagram','tiktok') or not isinstance(profile.get('name'),str) or not 1<=len(profile['name'])<=120:
        raise ValueError('bounded channel name and supported platform required')
    ZoneInfo(profile.get('timezone','Africa/Lagos'))
    if type(profile.get('enabled',True)) is not bool:raise ValueError('explicit enabled flag required')
    account=profile.get('account_reference')
    if account is not None and (not isinstance(account,str) or not 1<=len(account)<=200):raise ValueError('invalid public account reference')
    for name in ('evergreen_boost','evergreen_after_days','max_siblings_per_day'):
        value=profile.get(name,1)
        if not isinstance(value,(int,float)) or not math.isfinite(value) or not 0<=value<=365:raise ValueError('bounded calendar policy required')
    if type(profile.get('max_siblings_per_day',1)) is not int or profile.get('max_siblings_per_day',1)<1:raise ValueError('positive sibling limit required')
    if not isinstance(profile.get('rules',{}),dict):raise ValueError('calendar rules required')
    for kind,rule in profile.get('rules',{}).items():
        if kind not in ('long_form','short') or (kind=='long_form' and profile['platform'] in ('instagram','tiktok')):raise ValueError('unsupported platform format')
        if set(rule)!={'days','times','daily_max','weekly_max'}:raise ValueError('explicit days/times/frequency required')
        if not rule['days'] or len(set(rule['days']))!=len(rule['days']) or any(type(d) is not int or not 0<=d<=6 for d in rule['days']):raise ValueError('weekdays must be distinct integers Monday=0')
        if not rule['times'] or len(set(rule['times']))!=len(rule['times']) or len(rule['times'])>24:raise ValueError('distinct bounded time slots required')
        for value in rule['times']:
            if not isinstance(value,str) or len(value)!=5 or dt.time.fromisoformat(value).second:raise ValueError('HH:MM slots required')
        if type(rule['daily_max']) is not int or type(rule['weekly_max']) is not int or not 1<=rule['daily_max']<=24 or not 1<=rule['weekly_max']<=168:
            raise ValueError('bounded daily/weekly frequency required')
    return profile


def period(value,kind):
    start=dt.date.fromisoformat(value)
    if kind=='week':start-=dt.timedelta(days=start.weekday());end=start+dt.timedelta(days=7)
    elif kind=='month':start=start.replace(day=1);end=start+dt.timedelta(days=calendar.monthrange(start.year,start.month)[1])
    else:raise ValueError('week or month required')
    return start,end


def slots(profile,start,end):
    validate_profile(profile);zone=ZoneInfo(profile.get('timezone','Africa/Lagos'))
    result=[];skipped=[];day=start
    while day<end:
        for kind,rule in profile.get('rules',{}).items():
            if day.weekday() not in rule['days']:continue
            for value in sorted(rule['times'])[:rule['daily_max']]:
                local=dt.datetime.combine(day,dt.time.fromisoformat(value),zone)
                utc=local.astimezone(dt.timezone.utc)
                if utc.astimezone(zone).replace(tzinfo=None)!=local.replace(tzinfo=None):
                    skipped.append(local.isoformat());continue  # DST gap; ambiguous times use fold=0
                result.append({'kind':kind,'local':local.isoformat(),'utc':utc.isoformat(),'date':day.isoformat(),
                    'week':day.isocalendar()[:2]})
        day+=dt.timedelta(days=1)
    return sorted(result,key=lambda s:(s['utc'],s['kind'])),skipped


def render(rows,timezone):
    lines=['# Content calendar','',f'Time zone: {timezone}. Proposed times do not guarantee engagement.','',
        '| Local time | Content | Format | State |','|---|---|---|---|']
    for row in rows:lines.append(f"| {row['local']} | {str(row['title']).replace('|','/')} | {row['kind']} | {row['status']} |")
    return '\n'.join(lines)+'\n'


def ical(rows):
    def escape(value):return str(value).replace('\\','\\\\').replace('\r','').replace('\n',r'\n').replace(';',r'\;').replace(',',r'\,')
    def fold(value):
        chunks=[];line=''
        for char in value:
            if len((line+char).encode())>75:chunks.append(line);line=' '+char
            else:line+=char
        return '\r\n'.join([*chunks,line])
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Gilded Echo//Local Content Calendar//EN','CALSCALE:GREGORIAN']
    for row in rows:
        start=dt.datetime.fromisoformat(row['utc']).astimezone(dt.timezone.utc)
        lines+=['BEGIN:VEVENT','UID:'+escape(row['id'])+'@gilded-echo.local','DTSTAMP:'+start.strftime('%Y%m%dT%H%M%SZ'),
            'DTSTART:'+start.strftime('%Y%m%dT%H%M%SZ'),'SUMMARY:'+escape(row['title']),
            'DESCRIPTION:'+escape('Local '+row['status']+'; publishing requires separate approval and verification.'),'END:VEVENT']
    return '\r\n'.join(fold(line) for line in lines+['END:VCALENDAR',''])

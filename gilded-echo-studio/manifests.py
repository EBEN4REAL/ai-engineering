"""Production manifests: copyright attribution, research (fact-check) and subtitle formats.

These are the paper trail CLAUDE.md asks for (sections 7, 14 and 18):
  attribution.json / attribution.csv  one row per shot that uses an outside asset
  research_manifest.json / fact_check.md  every material claim, its sources and verification status
  captions.vtt  the burned-in subtitles, also as a separate WebVTT file
Nothing here touches the network; licences are judged from the metadata the visuals step recorded
from the provider's API.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
from pathlib import Path

# Legacy attribution-pattern classifier only; commercial approval is in compliance/.
OK_LICENCES = {'public domain', 'pdm', 'public domain mark', 'cc0', 'cc0 1.0', 'pixabay content license', 'original'}
CC_BY = re.compile(r'^cc[ -]?by(?: \d(?:\.\d)?)?(?: [a-z]{2,3})?$')        # CC BY 4.0, CC BY 2.0 de, CC BY 3.0 ...
BLOCKED = re.compile(r'\b(sa|nc|nd|share ?alike|non-?commercial|no ?deriv)', re.I)
CLAIM_STATUSES = ('verified', 'qualified', 'disputed', 'unverified')


def licence_status(licence: str) -> str:
    """Legacy credit category, NOT commercial or SaaS permission/rights verification."""
    name = (licence or '').strip().lower()
    if name in OK_LICENCES:
        return 'ok'
    if BLOCKED.search(name):
        return 'review'
    if name == 'by' or CC_BY.match(name):
        return 'attribution'
    return 'review'


def _clean_title(title: str) -> str:
    return re.sub(r'\.(jpe?g|png|tiff?)$', '', re.sub(r'^File:', '', str(title)), flags=re.I)


def modifications(pick: dict, motion: str | None) -> list[str]:
    """Plain-language list of what the production did to an asset (CC BY asks us to indicate changes)."""
    changes = []
    if pick.get('crop'):
        changes.append('cropped to region ' + ', '.join(f'{v:.2f}' for v in pick['crop']))
    if pick['kind'] == 'video':
        changes += ['trimmed', 'scaled to 1920x1080', 'colour graded']
    elif pick['kind'] == 'graphic':
        changes += ['blurred and darkened as a backdrop', 'shown framed inside an original graphic']
    else:
        changes.append({'print': 'shown as a framed print over a blurred copy',
                        'fit': 'shown whole over a blurred copy'}.get(motion or '', 'scaled and cropped to 16:9'))
        changes.append('slow camera move added')
    changes.append('subtitles burned in')
    return changes


def attribution_manifest(picks: dict, shots: list[dict], now: dt.date | None = None) -> list[dict]:
    """One row per shot that shows an outside asset (graphics with a photo backdrop included)."""
    rows = []
    for shot in shots:
        pick = picks.get(str(shot['index']))
        if not pick or pick.get('license') == 'original':
            continue
        local = Path(pick.get('local_path', ''))
        retrieved=(pick.get('provenance') or {}).get('retrieved_at')
        downloaded = retrieved[:10] if retrieved else None
        status = licence_status(pick.get('license', ''))
        credit = ''
        if status == 'attribution':
            credit = f"{_clean_title(pick.get('title', ''))} by {pick.get('artist') or 'Unknown'}, " \
                     f"{pick['license']}" + (' (cropped)' if pick.get('crop') else '')
        rows.append(dict(
            asset_id=pick['id'], shot=shot['index'] + 1,
            scene=f"{int(shot['start'] // 60)}:{int(shot['start'] % 60):02d}-{int(shot['end'] // 60)}:{int(shot['end'] % 60):02d}",
            narration=shot['text'][:120], provider=pick.get('provider', ''), kind=pick['kind'],
            title=_clean_title(pick.get('title', '')), source_url=pick.get('source', ''),
            creator=pick.get('artist') or 'Unknown', license=pick.get('license', ''),
            license_url=pick.get('license_url', ''), downloaded=downloaded,
            required_attribution=credit, modifications='; '.join(modifications(pick, shot['visual'].get('motion'))),
            licence_status=status,
            verification='Provider-supplied metadata only; see compliance_report.json for scoped commercial review and evidence gaps',
        ))
    return rows


def write_attribution(rows: list[dict], folder: Path) -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    js, cs = folder / 'attribution.json', folder / 'attribution.csv'
    js.write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    with cs.open('w', newline='') as f:
        if rows:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return js, cs


# ---------------------------------------------------------------- research

def research_problems(claims: list[dict]) -> list[str]:
    """Structural problems in a research manifest (missing sources, unknown statuses...)."""
    problems = []
    for n, c in enumerate(claims, 1):
        label = f"claim {n} ({c.get('claim', '')[:50]!r})"
        if c.get('status') not in CLAIM_STATUSES:
            problems.append(f"{label}: status must be one of {CLAIM_STATUSES}")
        if not c.get('sources'):
            problems.append(f'{label}: no source')
        if c.get('status') == 'unverified':
            problems.append(f'{label}: unverified claims cannot be published')
        if c.get('status') in ('qualified', 'disputed') and not c.get('note'):
            problems.append(f'{label}: explain the uncertainty in "note"')
    return problems


def write_research(claims: list[dict], folder: Path, title: str) -> Path:
    """research_manifest.json plus a readable fact_check.md."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'research_manifest.json').write_text(json.dumps(claims, indent=2, ensure_ascii=False))
    counts = {s: sum(c.get('status') == s for c in claims) for s in CLAIM_STATUSES}
    lines = [f'# Fact-check report: {title}', '',
             f"{len(claims)} material claims: " + ', '.join(f'{v} {k}' for k, v in counts.items() if v), '',
             'Statuses: **verified** (matches the cited sources), **qualified** (the narration hedges it, e.g. '
             '"around", "by one estimate"), **disputed** (the narration says the record is contested or missing), '
             '**unverified** (blocks publication).', '']
    for n, c in enumerate(claims, 1):
        beats = ', '.join(str(b + 1) for b in c.get('beats', []))
        lines += [f"## {n}. {c['claim']}", f"- Status: **{c.get('status')}**" + (f' (beats {beats})' if beats else ''),
                  *([f"- Date of event: {c['event_date']}"] if c.get('event_date') else [])]
        for s in c.get('sources', []):
            bits = [s.get('name', '')] + ([s['published']] if s.get('published') else [])
            lines.append(f"- Source: {', '.join(bits)}" + (f" <{s['url']}>" if s.get('url') else ' (no URL recorded)'))
        if c.get('note'):
            lines.append(f"- Note: {c['note']}")
        lines.append('')
    problems = research_problems(claims)
    lines += ['## Problems', *([f'- {p}' for p in problems] or ['- None found.'])]
    out = folder / 'fact_check.md'
    out.write_text('\n'.join(lines) + '\n')
    return out


# ---------------------------------------------------------------- subtitles

def srt_to_vtt(srt: str) -> str:
    """WebVTT from SRT: header, dots for milliseconds, cue numbers dropped."""
    out = ['WEBVTT', '']
    for block in re.split(r'\n\s*\n', srt.strip()):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        if lines and lines[0].strip().isdigit():
            lines = lines[1:]
        if not lines or '-->' not in lines[0]:
            continue
        lines[0] = re.sub(r'(\d\d:\d\d:\d\d),(\d\d\d)', r'\1.\2', lines[0])
        out += lines + ['']
    return '\n'.join(out)


def parse_srt(srt: str) -> list[tuple[float, float, str]]:
    def secs(stamp):
        h, m, rest = stamp.split(':')
        s, ms = rest.split(',')
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
    cues = []
    for block in re.split(r'\n\s*\n', srt.strip()):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if '-->' in line:
                a, b = [x.strip() for x in line.split('-->')]
                cues.append((secs(a), secs(b), ' '.join(lines[i + 1:])))
                break
    return cues

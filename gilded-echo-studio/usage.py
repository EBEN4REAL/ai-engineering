"""Production usage: what one documentary costs in machine time and storage, measured from its own files.

These measurements are the input to pricing (docs/COMMERCIALIZATION_ROADMAP.md). Nothing here is estimated that was
not measured: step times come from production_log.json (written by every studio.py step) and storage from the files
on disk. Money appears only when unit prices are configured (GILDED_ECHO_COST_PER_MACHINE_HOUR and
GILDED_ECHO_COST_PER_GB_MONTH, see settings.py); without them the report shows measurements only.

Also used by `studio.py <script> prune`, which lists render-cache clips the current render plan no longer uses.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import settings

RENDER_CLIP = re.compile(r'^(shot|card)_.+\.mp4$')
CHAPTER_FILE = re.compile(r'^chapter_(\d+)(_sub)?\.(mp4|key|srt)$')   # clean and subtitled chapters, their captions
DELIVERABLE_FILES = {'captions.srt', 'captions.vtt', 'description.txt', 'youtube_upload.md', 'attribution.json',
                     'attribution.csv', 'research_manifest.json', 'fact_check.md', 'publishing_schedule.md'}
CATEGORIES = ('deliverables', 'render cache', 'source media', 'narration and music', 'review and QA', 'other')
GB = 1e9


def category(rel: Path) -> str:
    """Which part of a production a file (path relative to the production folder) belongs to."""
    top, name = rel.parts[0], rel.name
    if name.endswith('.part.mp4') or name.endswith('.part'):
        return 'other'                                        # unfinished output, never a deliverable
    if top == 'render':
        return 'render cache'
    if top == 'visuals':
        return 'source media'
    if top == 'beats' or name in ('narration.wav', 'score.wav') or name.endswith('_cta.wav'):
        return 'narration and music'
    if top in ('review', 'qa'):
        return 'review and QA'
    if len(rel.parts) == 1 and (rel.suffix == '.mp4' or name in DELIVERABLE_FILES):
        return 'deliverables'
    if top == 'thumbnails':
        return 'deliverables'
    if top == 'shorts' and (rel.suffix in ('.mp4', '.srt') or name == 'shorts_upload.md'
                            or 'thumbnails' in rel.parts or 'with_cover' in rel.parts):
        return 'deliverables'
    return 'other'


def storage(root: Path) -> dict[str, int]:
    """Bytes per category for every file in a production folder."""
    sizes = dict.fromkeys(CATEGORIES, 0)
    for path in root.rglob('*'):
        if path.is_file():
            sizes[category(path.relative_to(root))] += path.stat().st_size
    return sizes


def stale_render_files(names: Iterable[str], current_clips: set[str], chapters: int) -> list[str]:
    """Render-cache files the current plan does not use: shot and card clips under other names (earlier versions of
    a shot) and assembled chapters past the last chapter. Unfinished .part files are left alone, because a render
    may be writing them right now."""
    stale = []
    for name in names:
        if '.part' in name:
            continue
        if RENDER_CLIP.match(name) and name not in current_clips:
            stale.append(name)
            continue
        match = CHAPTER_FILE.match(name)
        if match and int(match[1]) >= chapters:
            stale.append(name)
    return sorted(stale)


def stage_times(log: list[dict]) -> dict[str, dict]:
    """Per step: how often it ran, failed or was cancelled, total seconds, the longest and latest successful run,
    and (for runs logged since the performance work) CPU seconds, peak memory and the profile of the latest run."""
    steps: dict[str, dict] = {}
    for entry in log:
        step = steps.setdefault(entry['step'], dict(runs=0, failed=0, cancelled=0, total_seconds=0.0,
                                                    longest_ok=None, last_ok=None, cpu_seconds=None,
                                                    peak_rss_mb=None, profile=None))
        step['runs'] += 1
        step['total_seconds'] = round(step['total_seconds'] + entry.get('seconds', 0.0), 1)
        if 'cpu_seconds' in entry:
            step['cpu_seconds'] = round((step['cpu_seconds'] or 0.0) + entry['cpu_seconds'], 1)
        if 'peak_rss_mb' in entry:
            step['peak_rss_mb'] = max(step['peak_rss_mb'] or 0, entry['peak_rss_mb'])
        if entry.get('profile'):
            step['profile'] = entry['profile']
        if entry.get('status') == 'ok':
            step['last_ok'] = entry['seconds']
            step['longest_ok'] = max(step['longest_ok'] or 0.0, entry['seconds'])
        elif entry.get('status') == 'cancelled':
            step['cancelled'] += 1
        else:
            step['failed'] += 1
    return steps


PIPELINE = ('voice', 'score', 'visuals', 'review', 'render', 'kit', 'shorts', 'qa')


def build_report(slug: str, output_seconds: float, log: list[dict], sizes: dict[str, int], stale_bytes: int,
                 config: settings.Settings | None = None) -> dict:
    config = config or settings.get()
    steps = stage_times(log)
    minutes = output_seconds / 60
    longest = sum(s['longest_ok'] or 0.0 for s in steps.values())
    total_bytes = sum(sizes.values())
    report = dict(
        production=slug,
        output_minutes=round(minutes, 2),
        steps=steps,
        steps_not_logged=[s for s in PIPELINE if s not in steps and s != 'score'],   # render runs the score
        machine=next((e['machine'] for e in reversed(log) if e.get('machine')), None),
        compute=dict(longest_runs_seconds=round(longest, 1),
                     logged_seconds_all_runs=round(sum(s['total_seconds'] for s in steps.values()), 1)),
        storage_bytes=dict(sizes, total=total_bytes),
        stale_render_bytes=stale_bytes,
        per_output_minute=dict(
            compute_seconds=round(longest / minutes, 1) if minutes else None,
            storage_gb_all=round(total_bytes / GB / minutes, 3) if minutes else None,
            storage_gb_deliverables=round(sizes.get('deliverables', 0) / GB / minutes, 3) if minutes else None),
    )
    cost = {}
    if config.cost_per_machine_hour is not None:
        cost['compute_longest_runs'] = round(longest / 3600 * config.cost_per_machine_hour, 4)
        cost['compute_all_logged_runs'] = round(report['compute']['logged_seconds_all_runs'] / 3600 *
                                                config.cost_per_machine_hour, 4)
    if config.cost_per_gb_month is not None:
        cost['storage_per_month_everything'] = round(total_bytes / GB * config.cost_per_gb_month, 4)
        cost['storage_per_month_after_prune'] = round((total_bytes - stale_bytes) / GB * config.cost_per_gb_month, 4)
        cost['storage_per_month_deliverables_only'] = round(sizes.get('deliverables', 0) / GB *
                                                            config.cost_per_gb_month, 4)
    report['cost'] = cost or None
    report['costs_are_actual'] = False
    report['cost_basis'] = 'Deprecated environment-only scenario; undated, unversioned and not authoritative for billing or admission.'
    report['authoritative_cost_report'] = 'cost_report.json'
    report['rates'] = dict(per_machine_hour=config.cost_per_machine_hour, per_gb_month=config.cost_per_gb_month)
    return report


def _clock(seconds: float | None) -> str:
    if seconds is None:
        return '-'
    minutes, sec = divmod(round(seconds), 60)
    return f'{minutes}m {sec:02d}s' if minutes else f'{sec}s'


def render_markdown(report: dict) -> str:
    lines = [f"# Usage report: {report['production']}", '',
             'Measured from this production\'s own files. Step times are wall-clock times on the machine that ran '
             'them; re-runs after script edits are partly cached, so the longest successful run of each step is the '
             'closest logged figure to a production made from scratch.', '',
             f"- Finished documentary: {report['output_minutes']:.1f} minutes",
             f"- Machine: {report['machine'] or 'not recorded (older log entries)'}", '',
             '## Machine time per step', '',
             '| Step | Runs | Failed | Cancelled | Longest OK run | Latest OK run | All runs | CPU time | Peak memory '
             '| Profile |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|---|']
    for name, s in report['steps'].items():
        cpu = _clock(s['cpu_seconds']) if s.get('cpu_seconds') is not None else 'n/a'
        rss = f"{s['peak_rss_mb'] / 1024:.1f} GB" if s.get('peak_rss_mb') else 'n/a'
        lines.append(f"| {name} | {s['runs']} | {s['failed']} | {s.get('cancelled', 0)} | {_clock(s['longest_ok'])} | "
                     f"{_clock(s['last_ok'])} | {_clock(s['total_seconds'])} | {cpu} | {rss} | "
                     f"{s.get('profile') or 'n/a'} |")
    lines += ['', 'CPU time and peak memory are recorded for runs since the performance profiles were added; CPU time '
              'counts every core (an hour on 8 cores is 8 hours of CPU time).']
    per = report['per_output_minute']
    lines += ['', f"Longest runs added up: **{_clock(report['compute']['longest_runs_seconds'])}** "
              f"({per['compute_seconds']} s of machine time per finished minute)."]
    if report['steps_not_logged']:
        lines.append(f"Not in the log (ran before timing was recorded, or not yet run): "
                     f"{', '.join(report['steps_not_logged'])}. The total above leaves them out.")
    lines += ['', '## Storage', '', '| Part | Size |', '|---|---:|']
    for name in CATEGORIES:
        lines.append(f"| {name} | {report['storage_bytes'][name] / GB:.2f} GB |")
    lines += [f"| **total** | **{report['storage_bytes']['total'] / GB:.2f} GB** |", '',
              f"Stale render-cache clips (earlier versions of shots, safe to delete with `studio.py <script> prune "
              f"--apply`): **{report['stale_render_bytes'] / GB:.2f} GB**.",
              f"Per finished minute: {per['storage_gb_all']} GB kept in total, {per['storage_gb_deliverables']} GB "
              'of deliverables.', '', '## Cost', '']
    if report['cost']:
        lines.append('These are legacy, unverified environment-only estimates with no price date. '
                     'Use cost_report.json and the versioned pricing registry for financial decisions; '
                     'these values do not affect budget admission.')
        rates = report['rates']
        lines.append(f"Configured rates: {rates['per_machine_hour']} per machine hour, {rates['per_gb_month']} per "
                     'GB-month (currency as configured).')
        lines += [f'- {k.replace("_", " ")}: {v}' for k, v in report['cost'].items()]
    else:
        lines.append('No unit prices configured for the legacy scenario. Use the versioned pricing registry and '
                     '`studio.py <script> cost` for financial reports and dated assumptions.')
    return '\n'.join(lines) + '\n'

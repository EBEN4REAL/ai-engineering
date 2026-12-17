"""Assemble a watchable draft from the shots rendered so far.

Safe to run while cinematic_v2.py is still rendering: finished shot files are
copied to a snapshot folder first, and any shot that is missing or still being
written is replaced by a dark "visual coming" card of the same length. Uses the
real narration, music and soft subtitles (QuickTime: View > Subtitles).
"""
import hashlib
import json
import shutil
import subprocess
import media_process
import time
from pathlib import Path

FPS = 30
ROOT = Path('output/productions/why-the-roman-empire-really-fell').resolve()
WORK = ROOT / 'cinematic_v2'
DRAFT = WORK / 'draft'


def ffmpeg(*args, cwd=None):
    media_process.run(['ffmpeg', '-v', 'error', '-y', *map(str, args)], check=True, cwd=cwd)


def frame_count(path):
    try:
        out = media_process.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_packets',
                                       '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', str(path)],
                                      text=True, stderr=subprocess.DEVNULL)
        return int(out.strip())
    except (subprocess.CalledProcessError, ValueError):
        return -1


def placeholder(path, frames, number):
    text = f'Shot {number} - visual coming'
    base = f'color=c=0x15171c:s=1920x1080:r={FPS}'
    vf = f"drawtext=text='{text}':fontcolor=0x8a8f99:fontsize=42:x=(w-tw)/2:y=(h-th)/2"
    try:
        ffmpeg('-f', 'lavfi', '-i', base, '-vf', vf + ',setsar=1,format=yuv420p', '-frames:v', frames,
               '-c:v', 'libx264', '-preset', 'fast', '-crf', 19, path)
    except subprocess.CalledProcessError:  # no drawtext support: plain card
        ffmpeg('-f', 'lavfi', '-i', base, '-vf', 'setsar=1,format=yuv420p', '-frames:v', frames,
               '-c:v', 'libx264', '-preset', 'fast', '-crf', 19, path)


def main():
    plan = json.loads((WORK / 'shot_plan.json').read_text())
    if DRAFT.exists():
        shutil.rmtree(DRAFT)
    DRAFT.mkdir()
    names, ready = [], 0
    for shot in plan:
        ident = hashlib.sha256(json.dumps(shot, sort_keys=True).encode()).hexdigest()
        name = f"shot_{shot['index']:04d}_{ident[:8]}.mp4"
        source, copy = WORK / name, DRAFT / name
        fresh = source.is_file() and time.time() - source.stat().st_mtime > 5
        if fresh:
            shutil.copy2(source, copy)
        if fresh and frame_count(copy) == shot['frames']:
            ready += 1
        else:
            placeholder(copy, shot['frames'], shot['index'] + 1)
        names.append(name)
    (DRAFT / 'concat.txt').write_text(''.join(f"file '{n}'\n" for n in names))
    ffmpeg('-f', 'concat', '-safe', 0, '-i', 'concat.txt', '-c', 'copy', 'visuals.mp4', cwd=DRAFT)
    output = ROOT / 'draft_preview.mp4'
    ffmpeg('-i', DRAFT / 'visuals.mp4', '-i', ROOT / 'mixed.mp4', '-i', ROOT / 'documentary.srt',
           '-map', '0:v:0', '-map', '1:a:0', '-map', '2:s:0', '-c:v', 'copy', '-c:a', 'copy',
           '-c:s', 'mov_text', '-metadata:s:s:0', 'language=eng', '-disposition:s:0', 'default',
           '-movflags', '+faststart', output)
    shutil.rmtree(DRAFT)
    print(f'Draft: {output}\nShots with visuals: {ready}/{len(plan)}; placeholders: {len(plan) - ready}')


if __name__ == '__main__':
    main()

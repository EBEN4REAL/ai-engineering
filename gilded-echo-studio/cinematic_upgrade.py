"""Render approved widescreen historical reconstructions over existing documentary audio."""
import argparse
import math
import shutil
import subprocess
import media_process
import tempfile
from pathlib import Path
from PIL import Image, ImageOps

FPS = 30
WIDTH, HEIGHT = 1920, 1080


def run(*args, cwd=None):
    media_process.run([str(x) for x in args], cwd=cwd, check=True)


def duration(path):
    return float(media_process.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)], text=True).strip())


def render(root, seconds):
    root = root.resolve()
    source = root / 'mixed.mp4'
    captions = root / 'documentary.srt'
    assets = root / 'cinematic_assets'
    output = root / 'cinematic_upgrade.mp4'
    for path in (source, captions):
        if not path.is_file():
            raise SystemExit(f'Missing required file: {path}')
    if not captions.read_text(encoding='utf-8-sig').strip():
        raise SystemExit('Subtitle file is empty.')
    filters = media_process.check_output(['ffmpeg', '-hide_banner', '-filters'], text=True, stderr=subprocess.STDOUT)
    if not any(' subtitles ' in line for line in filters.splitlines()):
        raise SystemExit('FFmpeg needs the subtitles filter (libass). Install ffmpeg-full and update PATH.')
    images = sorted(p for p in assets.glob('*') if p.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'} and p.is_file())
    total = min(seconds, duration(source))
    frames = math.floor(total * FPS)
    if frames < FPS:
        raise SystemExit('Preview must be at least one second.')
    required = math.ceil(frames / (6 * FPS))
    if len(images) < required:
        raise SystemExit(f'Need at least {required} approved images in {assets}; found {len(images)}. No images will be repeated automatically.')
    images = images[:required]
    with tempfile.TemporaryDirectory(prefix='gilded-') as temp:
        work = Path(temp)
        shutil.copyfile(captions, work / 'captions.srt')
        base, remainder = divmod(frames, len(images))
        names = []
        for i, path in enumerate(images):
            count = base + (i < remainder)
            with Image.open(path) as raw:
                image = ImageOps.exif_transpose(raw).convert('RGB')
                # Fill the frame; keep subjects near the center when generating assets.
                image = ImageOps.fit(image, (WIDTH * 2, HEIGHT * 2), Image.Resampling.LANCZOS)
                image.save(work / 'still.jpg', quality=95)
            zoom = f'1+0.045*on/{max(count-1,1)}' if i % 2 == 0 else f'1.045-0.045*on/{max(count-1,1)}'
            vf = f"zoompan=z='{zoom}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={count}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p,setsar=1"
            name = f'shot_{i:04d}.mp4'
            print(f'Rendering {i+1}/{len(images)}: {path.name}', flush=True)
            run('ffmpeg','-v','error','-y','-i','still.jpg','-vf',vf,'-frames:v',count,'-an','-c:v','libx264','-preset','fast','-crf','19',name,cwd=work)
            names.append(name)
        (work/'concat.txt').write_text(''.join(f"file '{name}'\n" for name in names))
        run('ffmpeg','-v','error','-y','-f','concat','-safe','0','-i','concat.txt','-c','copy','visuals.mp4',cwd=work)
        style = 'FontName=Arial,FontSize=18,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=22,MarginL=30,MarginR=30'
        run('ffmpeg','-v','error','-y','-i','visuals.mp4','-i',source,'-map','0:v:0','-map','1:a:0','-vf',f"subtitles=filename=captions.srt:force_style='{style}'",'-t',f'{frames/FPS:.6f}','-c:v','libx264','-preset','fast','-crf','18','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',output,cwd=work)
    print(f'Finished: {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('output/productions/why-the-roman-empire-really-fell'))
    parser.add_argument('--seconds', type=float, default=30)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error('--seconds must be positive and finite')
    render(args.root, args.seconds)

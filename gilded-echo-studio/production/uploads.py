"""Bounded private media snapshots validated in an isolated, timed subprocess.

No archives, SVG, executable formats or arbitrary URLs cross this boundary. CPU
containers additionally bound parser memory/PIDs; native validation applies rlimits.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from production.security import UnsafeInput
from production.storage import relative_key


@contextmanager
def validated_upload(source, name, max_bytes):
    relative_key(name)
    suffix=Path(name).suffix.lower()
    if suffix not in ('.jpg','.jpeg','.png','.wav','.mp4'):
        raise UnsafeInput('only JPEG, PNG, WAV and MP4 media inputs are supported')
    source=Path(source)
    if source.is_symlink() or not source.is_file() or not 0<source.stat().st_size<=max_bytes:
        raise UnsafeInput('input must be a bounded regular media file')
    with tempfile.TemporaryDirectory(prefix='gilded-upload-') as temporary:
        safe=Path(temporary)/('input'+suffix)
        flags=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)
        with os.fdopen(os.open(source,flags),'rb') as src,safe.open('xb') as out:
            info=os.fstat(src.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise UnsafeInput('input must be a regular file')
            total=0
            while chunk:=src.read(min(1024*1024,max_bytes-total+1)):
                total+=len(chunk)
                if total>max_bytes:
                    raise UnsafeInput('input exceeds upload quota')
                out.write(chunk)
        result=subprocess.run([sys.executable,'-m','production.uploads',str(safe)],capture_output=True,timeout=25,
                              env={k:v for k,v in os.environ.items() if k in ('PATH','SYSTEMROOT','PYTHONPATH','GILDED_ECHO_FFPROBE')})
        if result.returncode:
            raise UnsafeInput('media failed bounded validation')
        yield safe


def inspect_media(path):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(15,15))
        # macOS does not reliably implement RLIMIT_AS for Python libraries.
        if sys.platform.startswith('linux'):
            resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_FSIZE,(64_000_000,64_000_000))
    except (ImportError,ValueError):
        pass
    suffix=path.suffix.lower()
    if suffix in ('.jpg','.jpeg','.png'):
        import warnings
        from PIL import Image
        Image.MAX_IMAGE_PIXELS=40_000_000
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(path) as image:
                expected='PNG' if suffix=='.png' else 'JPEG'
                if image.format!=expected or image.width*image.height>40_000_000:
                    raise UnsafeInput('image type or dimensions are invalid')
                image.verify()
    elif suffix=='.wav':
        import wave
        with wave.open(str(path),'rb') as audio:
            if not 1<=audio.getnchannels()<=8 or not 8000<=audio.getframerate()<=192000 or audio.getnframes()/audio.getframerate()>14400:
                raise UnsafeInput('audio bounds exceeded')
    elif suffix=='.mp4':
        result=subprocess.run([os.environ.get('GILDED_ECHO_FFPROBE','ffprobe'),'-v','error','-protocol_whitelist','file,pipe',
            '-max_alloc','67108864','-probesize','10000000','-analyzeduration','10000000','-show_entries',
            'format=duration,format_name:stream=codec_type,codec_name,width,height','-of','json',str(path)],capture_output=True,timeout=15,check=True)
        value=json.loads(result.stdout)
        if 'mp4' not in value['format']['format_name'] or not 0<float(value['format']['duration'])<=14400:
            raise UnsafeInput('invalid bounded MP4')
        if not value.get('streams') or any(s.get('codec_type') not in ('audio','video') or s.get('width',0)*s.get('height',0)>40_000_000 for s in value['streams']):
            raise UnsafeInput('unsupported media streams')
    else:
        raise UnsafeInput('unsupported input format')


if __name__=='__main__':
    inspect_media(Path(sys.argv[1]))

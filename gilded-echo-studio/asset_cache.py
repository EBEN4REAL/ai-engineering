"""Deduplicate immutable downloaded source bytes without changing attribution records.

Source files must be replaced atomically rather than edited in place: multiple
production filenames can be hard links to the same content-addressed object.
On filesystems that cannot hard-link, keep the original independent file.
"""
import errno
import hashlib
import os
from pathlib import Path
import tempfile

import settings


def intern(path: Path) -> Path:
    path = Path(path)
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    key = digest.hexdigest()
    target = settings.get().cache_root / 'assets' / key[:2] / key
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        try:
            os.link(path, target)
        except FileExistsError:
            pass
        if os.path.samefile(path, target):
            return path
        fd, name = tempfile.mkstemp(dir=path.parent, suffix='.part')
        os.close(fd)
        temporary = Path(name)
        temporary.unlink()
        os.link(target, temporary)
        temporary.replace(path)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.ENOTSUP, errno.EPERM):
            raise
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path

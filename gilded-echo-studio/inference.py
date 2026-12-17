"""Shared inference gate and atomic, content-addressed response storage.

A filesystem lock serializes local inference across productions to avoid loading competing
models into unified memory. The lock is released by the OS on cancellation or a crash.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import tempfile
import time

import settings
from errors import ProductionError


@contextmanager
def local_slot(timeout=600):
    path = settings.get().cache_root / 'inference.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ProductionError('timed out waiting for local inference capacity') from None
                time.sleep(0.1)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def response_path(identity, namespace='responses'):
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return settings.get().cache_root / namespace / key[:2] / (key + '.json')


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, suffix='.part', delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(value, out)
            out.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def release_unused_memory():
    """Return unused allocator blocks after a stage without importing/loading Torch."""
    import gc
    import sys
    gc.collect()
    torch = sys.modules.get('torch')
    if torch is None:
        return
    if torch.cuda.is_initialized():
        torch.cuda.empty_cache()
    if hasattr(torch, 'mps') and torch.backends.mps.is_available():
        torch.mps.empty_cache()

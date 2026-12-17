"""Process lifecycle for production steps: timeouts, graceful termination, a per-production lock, orphan cleanup and
removal of unfinished files.

Only processes this application started are ever signalled. Every ffmpeg child is recorded in the production's
registry (.gilded_echo/processes.json) with its PID, start time and command. A process counts as ours only if all three
still match, so a recycled PID that now belongs to another program is never touched. Nothing here changes system
power, thermal or fan behaviour.

The registry and lock live in the production folder named by GILDED_ECHO_RUN_DIR (set by studio.py for the
production it is working on); without it, commands still get timeouts and termination but no registry.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import signal
import subprocess
import time
from pathlib import Path

from errors import ProductionError

STATE_DIR = '.gilded_echo'
GRACE_SECONDS = 10


class Cancelled(BaseException):
    """The operator or a supervisor asked the production to stop (SIGTERM); unwinds like KeyboardInterrupt."""


def run_dir() -> Path | None:
    value = os.environ.get('GILDED_ECHO_RUN_DIR')
    return Path(value) if value else None


def process_identity(pid: int) -> tuple[str, str] | None:
    """(start time, command) of a live process, or None. Uses ps, which works on macOS and Linux."""
    try:
        out = subprocess.run(['ps', '-o', 'lstart=', '-o', 'command=', '-p', str(pid)], capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not out:
        return None
    parts = out.split()
    return ' '.join(parts[:5]), ' '.join(parts[5:])          # lstart is five fields: "Thu Dec 10 09:01:02 2026"


def pid_is_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid,0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # inability to inspect a process is not proof it stopped


@contextlib.contextmanager
def _registry(folder: Path):
    state = folder / STATE_DIR
    state.mkdir(parents=True, exist_ok=True)
    with open(state / 'processes.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = state / 'processes.json'
        entries = json.loads(path.read_text()) if path.exists() else {}
        yield entries
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(entries, indent=1))
        tmp.replace(path)


def register(proc: subprocess.Popen, cmd: list) -> None:
    folder = run_dir()
    if folder is None:
        return
    identity = process_identity(proc.pid)
    if identity is None:                     # already finished
        return
    with _registry(folder) as entries:
        entries[str(proc.pid)] = dict(started=identity[0], executable=str(cmd[0]), command=identity[1], owner=os.getpid())


def unregister(proc: subprocess.Popen) -> None:
    folder = run_dir()
    if folder is None:
        return
    with _registry(folder) as entries:
        entries.pop(str(proc.pid), None)


def is_ours(pid: int, entry: dict) -> bool:
    identity = process_identity(pid)
    return identity is not None and identity[0] == entry['started'] and (identity[1] == entry['command'] if 'command' in entry else
            identity[1].split()[0] == entry['executable'])


def terminate(proc_or_pid, grace: float = GRACE_SECONDS) -> None:
    """SIGTERM, then SIGKILL after the grace period. Accepts a Popen or the PID of a verified process of ours."""
    if not isinstance(proc_or_pid, int):            # a Popen (or anything with poll/terminate/wait)
        proc = proc_or_pid
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return
    pid = proc_or_pid
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.time() + grace
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.2)
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def stop_registered(folder: Path, owners: set[int] | None = None) -> list[int]:
    """Terminate registered processes that are verifiably ours (optionally only those started by `owners`).
    Entries for processes that are gone, or whose PID now belongs to another program, are dropped untouched."""
    stopped = []
    with _registry(folder) as entries:
        for pid_text, entry in list(entries.items()):
            pid = int(pid_text)
            if owners is not None and entry.get('owner') not in owners:
                continue
            if is_ours(pid, entry):
                terminate(pid)
                stopped.append(pid)
            entries.pop(pid_text, None)
    return stopped


def start(cmd: list, **kwargs) -> subprocess.Popen:
    """Popen that records the child in the production registry (pair with finish())."""
    from costs.runtime import check
    check()
    cmd=[str(c) for c in cmd]
    if os.environ.get('GILDED_ECHO_UNTRUSTED_MEDIA')=='1' and Path(cmd[0]).name in ('ffmpeg','ffprobe'):
        # Apply input policy to every input (FFmpeg resets per-input options).
        guarded=cmd[:1]
        for item in cmd[1:]:
            if item=='-i':
                guarded+=['-protocol_whitelist','file,pipe,fd']
            guarded.append(item)
        cmd=guarded
    proc = subprocess.Popen([str(c) for c in cmd], **kwargs)
    try:
        register(proc, cmd)
    except BaseException:
        terminate(proc)
        raise
    return proc


def finish(proc: subprocess.Popen, timeout: float, what: str) -> int:
    """Wait for a started process; stop it if it runs past the timeout or the wait is interrupted."""
    try:
        return proc.wait(timeout)
    except subprocess.TimeoutExpired:
        terminate(proc)
        raise ProductionError(f'{what} timed out after {timeout:g} s and was stopped') from None
    except BaseException:
        terminate(proc)
        raise
    finally:
        unregister(proc)


def run(cmd: list, timeout: float, what: str, cwd=None, capture: bool = False) -> subprocess.CompletedProcess:
    """Run a command with a timeout and graceful termination; raise CalledProcessError on failure."""
    proc = start(cmd, cwd=cwd, stdout=subprocess.PIPE if capture else None,
                 stderr=subprocess.PIPE if capture else None)
    if capture:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            terminate(proc)
            unregister(proc)
            raise ProductionError(f'{what} timed out after {timeout:g} s and was stopped') from None
        except BaseException:
            terminate(proc)
            unregister(proc)
            raise
        unregister(proc)
        code = proc.returncode
    else:
        out = err = None
        code = finish(proc, timeout, what)
    if code:
        raise subprocess.CalledProcessError(code, [str(c) for c in cmd], out, err)
    return subprocess.CompletedProcess(cmd, code, out, err)


class ProductionLock:
    """One writer per production. A lock left by a dead (or recycled-PID) process is taken over, and that process's
    unfinished children and .part files are cleaned up first."""

    def __init__(self, folder: Path, step: str):
        self.folder, self.step = folder, step
        self.path = folder / STATE_DIR / 'lock.json'
        self.recovered: dict = {}
        self._guard = None

    def acquire(self) -> 'ProductionLock':
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._guard = open(self.path.with_suffix('.guard'), 'a')
        try:
            fcntl.flock(self._guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._guard.close()
            self._guard = None
            raise ProductionError('another studio process is working on this production') from None
        try:
            return self._acquire_state()
        except BaseException:
            self._guard.close()
            self._guard = None
            raise

    def _acquire_state(self):
        if self.path.exists():
            held = json.loads(self.path.read_text())
            identity = process_identity(held['pid'])
            if held['pid'] != os.getpid() and identity is not None and identity[0] == held['started']:
                raise ProductionError(f"another studio process (pid {held['pid']}, step {held['step']}) is working on "
                                      f'{self.folder.name}; wait for it or stop it first')
            self.recovered = dict(previous_pid=held['pid'], orphans=stop_registered(self.folder))
        orphans = stop_registered(self.folder)
        if orphans:
            self.recovered['orphans'] = self.recovered.get('orphans', []) + orphans
        parts = remove_part_files(self.folder)       # holding the lock: nothing else can be writing them
        if parts:
            self.recovered['part_files'] = parts
        me = process_identity(os.getpid())
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(pid=os.getpid(), started=me[0] if me else '', step=self.step,
                                       since=time.strftime('%Y-%m-%dT%H:%M:%S'))))
        tmp.replace(self.path)
        return self

    def release(self) -> None:
        with contextlib.suppress(FileNotFoundError, json.JSONDecodeError):
            if json.loads(self.path.read_text()).get('pid') == os.getpid():
                self.path.unlink()
        if self._guard is not None:
            self._guard.close()
            self._guard = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()


def remove_part_files(folder: Path) -> list[str]:
    """Delete unfinished outputs (*.part, *.part.mp4) in a production's render/ and shorts/ folders. Call only while
    holding the production lock, which guarantees nothing is writing them."""
    removed = []
    for sub in ('', 'beats', 'render', 'shorts'):
        directory = folder / sub
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            if path.is_file() and (path.name.endswith(('.part.mp4', '.part.wav')) or path.suffix == '.part'):
                path.unlink()
                removed.append(f'{sub}/{path.name}')
    return removed


def install_signal_handlers() -> None:
    """SIGTERM (from a supervisor or `kill`) unwinds the step like Ctrl-C, so children are stopped and unfinished
    files removed. Called by the command line only."""
    def stop(signum, frame):
        raise Cancelled(f'received signal {signum}')
    signal.signal(signal.SIGTERM, stop)

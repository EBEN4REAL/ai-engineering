"""Bounded FFmpeg execution for older CLI helpers.

Production rendering uses studio/encoding directly. This adapter keeps older tools
on the same binary, thread budget and lifecycle without rewriting their filter graphs.
"""
from pathlib import Path
import subprocess

import encoding
import lifecycle
import settings


def prepare(command):
    cmd = list(map(str, command))
    tool = Path(cmd[0]).name
    if tool not in ('ffmpeg', 'ffprobe'):
        return cmd
    config = settings.get()
    cmd[0] = config.ffmpeg if tool == 'ffmpeg' else config.ffprobe
    if tool == 'ffprobe':
        return cmd
    res = settings.resources(config)
    if res.profile == 'legacy':
        return cmd
    # Bound decoding as well as filters. Output-specific thread options below
    # still take precedence for encoders selected by these older tools.
    cmd[1:1] = ['-threads', str(res.encoder_threads), '-filter_threads', str(res.filter_threads),
                '-filter_complex_threads', str(res.filter_threads)]
    if any(cmd[i:i+2] in (['-c:v', 'libx264'], ['-vcodec', 'libx264']) for i in range(len(cmd)-1)):
        plan = encoding.plan(config, res)
        remove = {'-c:v', '-vcodec', '-preset', '-crf', '-pix_fmt', '-threads'}
        cleaned = cmd[:1]
        i = 1
        while i < len(cmd):
            if cmd[i] in remove:
                i += 2
            else:
                cleaned.append(cmd[i])
                i += 1
        # These helpers each write one output; never add encoding to stream copies.
        cmd = cleaned[:1] + ['-threads', str(res.encoder_threads)] + cleaned[1:-1] + plan.final.args() + cleaned[-1:]
    return cmd


def run(command, *, check=False, capture_output=False, text=False, timeout=None, cwd=None,
        stdout=None, stderr=None):
    cmd = prepare(command)
    limit = timeout or (30 if Path(str(command[0])).name == 'ffprobe' else settings.ffmpeg_timeout(3600))
    if capture_output:
        if stdout is not None or stderr is not None:
            raise ValueError('capture_output conflicts with stdout/stderr')
        stdout = stderr = subprocess.PIPE
    proc = lifecycle.start(cmd, cwd=cwd, stdout=stdout, stderr=stderr, text=text)
    try:
        out, err = proc.communicate(timeout=limit)
    except BaseException:
        lifecycle.terminate(proc)
        raise
    finally:
        lifecycle.unregister(proc)
    result = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check:
        result.check_returncode()
    return result


def check_output(command, *, text=False, stderr=None, cwd=None, timeout=None):
    return run(command, stdout=subprocess.PIPE, stderr=stderr, text=text, cwd=cwd,
               timeout=timeout, check=True).stdout

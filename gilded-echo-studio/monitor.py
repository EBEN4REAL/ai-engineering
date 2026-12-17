"""Resource monitoring without extra dependencies: memory available, CPU and memory of a process tree, GPU
utilisation and thermal state where the operating system reports them without administrator rights.

macOS: available memory from kern.memorystatus_level (the share of memory the kernel considers available, the basis
of Activity Monitor's memory pressure), GPU "Device Utilization %" from ioreg (Metal work only: the hardware video
encoder is a separate media engine that this does not include), thermal limits from `pmset -g therm` (read only).
Linux: MemAvailable from /proc/meminfo; GPU and thermal are not sampled.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

import settings


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def available_memory_gb() -> float | None:
    if sys.platform == 'darwin':
        level = _run(['sysctl', '-n', 'kern.memorystatus_level']).strip()
        total = settings.total_memory_gb()
        return round(int(level) / 100 * total, 2) if level.isdigit() and total else None
    try:
        for line in open('/proc/meminfo'):
            if line.startswith('MemAvailable:'):
                return round(int(line.split()[1]) / 2 ** 20, 2)
    except OSError:
        pass
    return None


def gpu_utilization() -> int | None:
    if sys.platform != 'darwin':
        return None
    match = re.search(r'"Device Utilization %"=(\d+)', _run(['ioreg', '-r', '-d', '1', '-c', 'IOAccelerator']))
    return int(match[1]) if match else None


def thermal_state() -> dict:
    """{'cpu_speed_limit': percent, ...} from pmset (macOS, read only); empty when unavailable."""
    if sys.platform != 'darwin':
        return {}
    text = _run(['pmset', '-g', 'therm'])
    return {key.lower(): int(value) for key, value in re.findall(r'(CPU_\w+_Limit)\s*=\s*(\d+)', text)}


def tree_usage(root_pid: int) -> tuple[float, float, int]:
    """(resident memory in MB, CPU percent, process count) of a process and all its descendants."""
    rows = []
    for line in _run(['ps', '-A', '-o', 'pid=', '-o', 'ppid=', '-o', 'rss=', '-o', '%cpu=']).splitlines():
        parts = line.split()
        if len(parts) == 4:
            try:
                rows.append((int(parts[0]), int(parts[1]), int(parts[2]), float(parts[3].replace(',', '.'))))
            except ValueError:
                continue
    children: dict[int, list] = {}
    for pid, ppid, rss, cpu in rows:
        children.setdefault(ppid, []).append((pid, rss, cpu))
    info = {pid: (rss, cpu) for pid, _, rss, cpu in rows}
    if root_pid not in info:
        return 0.0, 0.0, 0
    total_rss, total_cpu, count, stack = 0, 0.0, 0, [root_pid]
    while stack:
        pid = stack.pop()
        rss, cpu = info.get(pid, (0, 0.0))
        total_rss, total_cpu, count = total_rss + rss, total_cpu + cpu, count + 1
        stack += [child for child, _, _ in children.get(pid, [])]
    return total_rss / 1024, total_cpu, count


@dataclass
class Monitor:
    """Samples a process tree in a background thread: peak and mean memory and CPU, GPU, minimum free memory."""
    root_pid: int = field(default_factory=os.getpid)
    interval: float = 1.0
    samples: int = 0
    peak_rss_mb: float = 0.0
    peak_cpu_percent: float = 0.0
    cpu_percent_sum: float = 0.0
    peak_processes: int = 0
    peak_gpu_percent: int | None = None
    gpu_percent_sum: float = 0.0
    gpu_samples: int = 0
    min_available_gb: float | None = None
    thermal_start: dict = field(default_factory=dict)
    thermal_end: dict = field(default_factory=dict)

    def __post_init__(self):
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval)

    def sample(self):
        rss, cpu, count = tree_usage(self.root_pid)
        self.samples += 1
        self.peak_rss_mb = max(self.peak_rss_mb, rss)
        self.peak_cpu_percent = max(self.peak_cpu_percent, cpu)
        self.cpu_percent_sum += cpu
        self.peak_processes = max(self.peak_processes, count)
        gpu = gpu_utilization()
        if gpu is not None:
            self.peak_gpu_percent = max(self.peak_gpu_percent or 0, gpu)
            self.gpu_percent_sum += gpu
            self.gpu_samples += 1
        free = available_memory_gb()
        if free is not None:
            self.min_available_gb = free if self.min_available_gb is None else min(self.min_available_gb, free)

    def __enter__(self):
        self.thermal_start = thermal_state()
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=5)
        self.thermal_end = thermal_state()

    def summary(self) -> dict:
        return dict(samples=self.samples, peak_rss_mb=round(self.peak_rss_mb, 1),
                    peak_cpu_percent=round(self.peak_cpu_percent, 1),
                    mean_sampled_cpu_percent=round(self.cpu_percent_sum / self.samples, 1) if self.samples else None,
                    peak_processes=self.peak_processes, peak_gpu_percent=self.peak_gpu_percent,
                    mean_gpu_percent=round(self.gpu_percent_sum / self.gpu_samples, 1) if self.gpu_samples else None,
                    min_available_memory_gb=self.min_available_gb, thermal_start=self.thermal_start,
                    thermal_end=self.thermal_end)


def wait_for_memory(needed_gb: float, busy: bool, poll: float = 2.0, limit: float = 120.0) -> float:
    """Before starting another job: wait (up to `limit` s) while available memory is under `needed_gb` and other jobs
    are still running (`busy`), so finishing jobs can free memory. Returns seconds waited. Never blocks when nothing
    else is running, so a production cannot deadlock on a busy machine."""
    waited = 0.0
    while busy and needed_gb and waited < limit:
        free = available_memory_gb()
        if free is None or free >= needed_gb:
            break
        time.sleep(poll)
        waited += poll
    return waited

"""Process-tree resident memory (RSS) peak monitoring for local inference benchmarks."""

from __future__ import annotations

import resource
import subprocess
import sys
import threading
import time
from typing import Any

UNIFIED_MEMORY_LIMITATION_NOTE = (
    "量測對象為本機推論子程序樹之常駐記憶體峰值 RSS（MB），透過 macOS `ps -o rss=` "
    "以 100ms 週期輪詢整個程序樹加總並取峰值，輔以 `resource.getrusage(RUSAGE_CHILDREN)` 作為對照。"
    "限制說明：在 Apple Silicon 統一記憶體（Unified Memory）架構下，MLX / Metal GPU 配置之 "
    "wired/IOSurface 緩衝區不一定完整計入 CPU process RSS，因此本數值屬保守下界參考，"
    "不等同系統層 Metal 實體記憶體總占用。"
)


def _collect_descendant_pids(root_pid: int) -> list[int]:
    """Return root_pid and all live descendant PIDs using pgrep."""
    seen: list[int] = [int(root_pid)]
    seen_set: set[int] = {int(root_pid)}
    queue: list[int] = [int(root_pid)]

    while queue:
        parent = queue.pop(0)
        try:
            proc = subprocess.run(
                ["pgrep", "-P", str(parent)],
                capture_output=True,
                text=True,
                check=False,
                timeout=1.0,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        for token in proc.stdout.split():
            if token.isdigit():
                child = int(token)
                if child not in seen_set:
                    seen_set.add(child)
                    seen.append(child)
                    queue.append(child)
    return seen


def measure_process_tree_rss_mb(root_pid: int) -> float:
    """Measure combined resident set size (RSS) in MB for root_pid and its descendants."""
    pids = _collect_descendant_pids(root_pid)
    if not pids:
        return 0.0
    pid_csv = ",".join(str(p) for p in pids)
    try:
        proc = subprocess.run(
            ["ps", "-o", "rss=", "-p", pid_csv],
            capture_output=True,
            text=True,
            check=False,
            timeout=1.0,
        )
    except (OSError, subprocess.SubprocessError):
        return 0.0
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0.0

    total_kb = 0
    for line in proc.stdout.splitlines():
        token = line.strip()
        if token.isdigit():
            total_kb += int(token)
    return round(total_kb / 1024.0, 2)


def get_children_maxrss_mb() -> float:
    """Return resource.getrusage(RUSAGE_CHILDREN).ru_maxrss converted to MB."""
    maxrss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    if sys.platform == "darwin":
        # macOS reports ru_maxrss in bytes
        return round(maxrss / (1024.0 * 1024.0), 2)
    # Linux reports ru_maxrss in kilobytes
    return round(maxrss / 1024.0, 2)


class ProcessRSSMonitor:
    """Background poller tracking peak RSS (MB) of a child process tree."""

    def __init__(self, pid: int, *, poll_interval_s: float = 0.1) -> None:
        self.pid = int(pid)
        self.poll_interval_s = max(0.02, float(poll_interval_s))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.peak_rss_mb: float = 0.0
        self.samples: int = 0

    def sample_once(self) -> float:
        rss_mb = measure_process_tree_rss_mb(self.pid)
        with self._lock:
            self.samples += 1
            if rss_mb > self.peak_rss_mb:
                self.peak_rss_mb = rss_mb
        return rss_mb

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self.sample_once()
            self._stop_event.wait(self.poll_interval_s)

    def start(self) -> "ProcessRSSMonitor":
        self.sample_once()
        self._thread = threading.Thread(target=self._run, name=f"rss-mon-{self.pid}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self.sample_once()
        with self._lock:
            return {
                "peak_rss_mb": round(self.peak_rss_mb, 2),
                "poll_samples": self.samples,
                "poll_interval_s": self.poll_interval_s,
                "method": "ps_tree_rss_polling_plus_rusage_children",
                "limitation_note": UNIFIED_MEMORY_LIMITATION_NOTE,
            }

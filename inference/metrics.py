"""与 C5 一致的单张端到端延迟和进程内存。"""

import math
import statistics
import sys
import threading
import time
from functools import lru_cache

_MIB = 1024 ** 2
_last_measurement = None


@lru_cache(maxsize=1)
def _windows_memory_api():
    import ctypes
    from ctypes import wintypes

    class MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            *[(name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                "PagefileUsage", "PeakPagefileUsage",
            )],
        ]

    current = ctypes.windll.kernel32.GetCurrentProcess
    current.restype = wintypes.HANDLE
    query = ctypes.windll.psapi.GetProcessMemoryInfo
    query.argtypes = (wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
    query.restype = wintypes.BOOL
    return MemoryCounters, query, current(), ctypes


def _windows_rss() -> tuple[float | None, float | None]:
    MemoryCounters, query, process, ctypes = _windows_memory_api()
    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if query(process, ctypes.byref(counters), counters.cb):
        return counters.WorkingSetSize / _MIB, counters.PeakWorkingSetSize / _MIB
    return None, None


def rss_snapshot() -> tuple[float | None, float | None]:
    """进程当前及历史峰值 RSS，单位 MiB。"""
    if sys.platform == "win32":
        return _windows_rss()
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", encoding="ascii") as stream:
                fields = {name: int(value.split()[0]) / 1024 for name, value in (
                    line.split(":", 1) for line in stream if line.startswith(("VmRSS:", "VmHWM:"))
                )}
            return fields.get("VmRSS"), fields.get("VmHWM")
        except (OSError, ValueError):
            pass
    try:
        import resource
    except ImportError:
        return None, None
    unit = _MIB if sys.platform == "darwin" else 1024
    return None, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / unit


def percentile(samples, fraction: float) -> float:
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    index = (len(ordered) - 1) * fraction
    lower, upper = math.floor(index), math.ceil(index)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def measure_latency(engine, image_paths: list, warmup: int = 10, repeat: int = 100) -> dict:
    global _last_measurement
    if not image_paths or warmup < 0 or repeat < 1:
        raise ValueError("需要至少一张图片、非负预热次数及至少一次正式测量")
    for index in range(warmup):
        engine.predict(image_paths[index % len(image_paths)])
    load = getattr(engine, "load_info", None)
    current, _ = rss_snapshot()
    peak = current
    stop = threading.Event()

    def sample_memory() -> None:
        nonlocal peak
        while not stop.wait(0.020):
            rss, _ = rss_snapshot()
            if rss is not None and (peak is None or rss > peak):
                peak = rss

    sampler = threading.Thread(target=sample_memory, name="gtclient-benchmark-rss", daemon=True)
    sampler.start()
    samples = []
    try:
        for index in range(repeat):
            start = time.perf_counter()
            engine.predict(image_paths[index % len(image_paths)])
            samples.append((time.perf_counter() - start) * 1000)
    finally:
        stop.set()
        sampler.join()
    current, _ = rss_snapshot()
    if current is not None and (peak is None or current > peak):
        peak = current
    _last_measurement = {"rss_before_mb": load["rss_before_mb"] if load else None, "rss_peak_mb": peak}
    return {
        "mean": statistics.fmean(samples), "p50": percentile(samples, 0.5),
        "p95": percentile(samples, 0.95), "min": min(samples), "max": max(samples),
    }


def measure_memory() -> dict:
    """返回最近一次正式测量的 20 ms RSS 采样结果。"""
    if _last_measurement is not None:
        return dict(_last_measurement)
    from .engine import get_engine

    current, peak = rss_snapshot()
    model = get_engine().load_info
    return {"rss_before_mb": model["rss_before_mb"] if model else current, "rss_peak_mb": peak}


def measure_power() -> dict | None:
    """当前环境没有可通用读取的实测功耗。"""
    return None

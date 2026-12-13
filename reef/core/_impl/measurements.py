"""Dated host facts, separate from resource grants and hardware enforcement."""

import os
from pathlib import Path
import shutil
import time


def _cgroup_directories():
    """Consider the visible cgroup v2 hierarchy, including parent quotas."""
    root = Path("/sys/fs/cgroup")
    try:
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if not line.startswith("0::/"):
                continue
            path = root / line[4:].lstrip("/")
            if ".." not in path.parts:
                while path != root:
                    yield path
                    path = path.parent
            yield root
            return
    except (OSError, UnicodeError):
        return


def _cpu_memory():
    source = "cpu_affinity" if hasattr(os, "sched_getaffinity") else "os_cpu_count"
    try:
        cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    except OSError:
        cpus = None
    memory = {"total_bytes": None, "available_bytes": None, "source": "unavailable"}
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, value = line.split(":", 1)
            if key in {"MemTotal", "MemAvailable"} and value.strip().endswith(" kB"):
                values[key] = int(value.strip().split()[0]) * 1024
        if set(values) == {"MemTotal", "MemAvailable"}:
            memory = {"total_bytes": values["MemTotal"], "available_bytes": values["MemAvailable"],
                      "source": "proc_meminfo"}
    except (OSError, ValueError):
        pass
    for directory in _cgroup_directories():
        try:
            quota, period = (directory / "cpu.max").read_text(encoding="ascii").split()
            if cpus is not None and quota != "max" and int(quota) // int(period) < cpus:
                cpus, source = int(quota) // int(period), "cgroup_v2"
        except FileNotFoundError:
            pass
        except (OSError, ValueError, ZeroDivisionError):
            cpus, source = None, "unavailable"
        try:
            limit = (directory / "memory.max").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            limit = ""
        if limit == "max" or memory["available_bytes"] is None:
            continue
        try:
            used = int((directory / "memory.current").read_text(encoding="ascii"))
            memory = {"total_bytes": min(memory["total_bytes"], int(limit)),
                      "available_bytes": min(memory["available_bytes"], max(0, int(limit) - used)),
                      "source": "proc_meminfo_and_cgroup_v2"}
        except (OSError, ValueError):
            memory = {"total_bytes": None, "available_bytes": None, "source": "unavailable"}
    return cpus, source, memory


def observe_host(root):
    cpus, source, memory = _cpu_memory()
    try:
        usage = shutil.disk_usage(root)
        storage = {"total_bytes": usage.total, "available_bytes": usage.free, "source": "filesystem"}
    except OSError:
        storage = {"total_bytes": None, "available_bytes": None, "source": "unavailable"}
    return {"observed_at_ns": time.time_ns(), "cpu_count": cpus, "cpu_source": source,
            "memory": memory, "storage": storage, "hardware_enforcement": "not_configured"}

"""Dated host facts, separate from resource grants and hardware enforcement."""

import os
from pathlib import Path
import shutil
import time


def observe_host(root):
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
    try:
        usage = shutil.disk_usage(root)
        storage = {"total_bytes": usage.total, "available_bytes": usage.free, "source": "filesystem"}
    except OSError:
        storage = {"total_bytes": None, "available_bytes": None, "source": "unavailable"}
    return {"observed_at_ns": time.time_ns(), "cpu_count": cpus, "cpu_source": source,
            "memory": memory, "storage": storage, "hardware_enforcement": "not_configured"}

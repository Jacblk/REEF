"""Dated host facts, separate from resource grants and hardware enforcement."""

import math
import os
from pathlib import Path
import re
import shutil
import time


_START_ID = re.compile(r"[0-9a-f]{32}")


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
            available = max(0, int(limit) - used)
            memory = {"total_bytes": min(memory["total_bytes"], int(limit)),
                      "available_bytes": min(memory["available_bytes"], available),
                      "cgroup_available_bytes": min(memory.get("cgroup_available_bytes", available), available),
                      "source": "proc_meminfo_and_cgroup_v2"}
        except (OSError, ValueError):
            memory = {"total_bytes": None, "available_bytes": None, "source": "unavailable"}
    return cpus, source, memory


def _read_nonneg_int(path):
    try:
        value = int(path.read_text(encoding="ascii").strip())
        return value if value >= 0 else None
    except (OSError, ValueError, UnicodeError):
        return None


def _read_keyed_int(path, key):
    try:
        for line in path.read_text(encoding="ascii").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == key:
                value = int(parts[1])
                return value if value >= 0 else None
    except (OSError, ValueError, UnicodeError):
        return None
    return None


def _read_cpu_psi(path):
    try:
        for line in path.read_text(encoding="ascii").splitlines():
            if not line.startswith("some "):
                continue
            fields = {}
            for token in line.split()[1:]:
                if "=" not in token:
                    continue
                name, raw = token.split("=", 1)
                if name in {"avg10", "avg60"}:
                    parsed = float(raw)
                    if not math.isfinite(parsed) or parsed < 0.0:
                        return None
                    fields[name] = parsed
            if set(fields) == {"avg10", "avg60"}:
                return {"some_avg10": fields["avg10"], "some_avg60": fields["avg60"]}
            return None
    except (OSError, ValueError, UnicodeError):
        return None
    return None


def _resolve_guest_cgroup(pid, start_id, cgroup_root, proc_root, uid):
    try:
        resolved_root = cgroup_root.resolve(strict=True)
    except OSError:
        return None
    if not resolved_root.is_dir():
        return None

    def _safe_subdir(relative):
        if "\x00" in relative:
            return None
        rel = Path(relative.lstrip("/"))
        if not rel.parts or ".." in rel.parts:
            return None
        candidate = cgroup_root / rel
        try:
            if candidate.is_symlink() or not candidate.is_dir():
                return None
            resolved = candidate.resolve(strict=True)
            if resolved != resolved_root / rel or resolved == resolved_root:
                return None
        except (OSError, ValueError):
            return None
        return candidate, "/" + rel.as_posix()

    if type(pid) is int and pid > 0:
        try:
            for line in (proc_root / str(pid) / "cgroup").read_text(encoding="utf-8").splitlines():
                if not line.startswith("0::/"):
                    continue
                found = _safe_subdir(line[4:].strip())
                if found is not None:
                    return found
        except (OSError, UnicodeError):
            pass

    if type(start_id) is str and _START_ID.fullmatch(start_id):
        effective_uid = uid if type(uid) is int and uid >= 0 else (os.geteuid() if hasattr(os, "geteuid") else None)
        if effective_uid is not None:
            unit = f"reef-guest-{start_id}.service"
            rel = f"user.slice/user-{effective_uid}.slice/user@{effective_uid}.service/app.slice/{unit}"
            found = _safe_subdir(rel)
            if found is not None:
                return found
    return None


def observe_guest_cgroup(pid, *, start_id=None, cgroup_root=Path("/sys/fs/cgroup"),
                         proc_root=Path("/proc"), uid=None):
    """Read per-VM cgroup v2 metrics directly from /sys/fs/cgroup without fabricating zeros."""
    observed_at_ns = time.time_ns()
    unavailable = {
        "observed_at_ns": observed_at_ns,
        "available": False,
        "source": "unavailable",
        "cgroup_path": None,
        "memory_current_bytes": None,
        "inactive_file_bytes": None,
        "working_set_bytes": None,
        "oom_kill_count": None,
        "cpu_pressure": None,
    }
    located = _resolve_guest_cgroup(pid, start_id, Path(cgroup_root), Path(proc_root), uid)
    if located is None:
        return unavailable
    directory, cgroup_path = located
    memory_current = _read_nonneg_int(directory / "memory.current")
    inactive_file = _read_keyed_int(directory / "memory.stat", "inactive_file")
    working_set = (max(0, memory_current - inactive_file)
                   if memory_current is not None and inactive_file is not None else None)
    oom_kill = _read_keyed_int(directory / "memory.events", "oom_kill")
    cpu_pressure = _read_cpu_psi(directory / "cpu.pressure")
    if memory_current is None and oom_kill is None and cpu_pressure is None:
        return unavailable
    return {
        "observed_at_ns": observed_at_ns,
        "available": True,
        "source": "cgroup_v2",
        "cgroup_path": cgroup_path,
        "memory_current_bytes": memory_current,
        "inactive_file_bytes": inactive_file,
        "working_set_bytes": working_set,
        "oom_kill_count": oom_kill,
        "cpu_pressure": cpu_pressure,
    }


def observe_host(root):
    cpus, source, memory = _cpu_memory()
    try:
        usage = shutil.disk_usage(root)
        storage = {"total_bytes": usage.total, "available_bytes": usage.free, "source": "filesystem"}
    except OSError:
        storage = {"total_bytes": None, "available_bytes": None, "source": "unavailable"}
    return {"observed_at_ns": time.time_ns(), "cpu_count": cpus, "cpu_source": source,
            "memory": memory, "storage": storage, "hardware_enforcement": "not_configured"}

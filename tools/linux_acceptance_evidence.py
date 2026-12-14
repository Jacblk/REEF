#!/usr/bin/env python3
"""Collect read-only evidence for the dedicated Linux Reef VM acceptance checklist.

The report records host facts. It does not start Core, open a Reef database,
call a provider, or decide that native acceptance passed. Passing this tool's
offline tests is not native acceptance. See docs/linux-acceptance.md.

Offline fixture directory (every file is optional; a symlink is refused):

  boot_id          contents of /proc/sys/kernel/random/boot_id
  proc_stat        contents of /proc/stat
  meminfo          contents of /proc/meminfo
  df               stdout of: df -P -B1
  processes        stdout of: ps -eo pid=,rss=,etimes=,args=
  du.tsv           lines of: label<TAB>bytes
  units/<unit>     stdout of: systemctl show <unit> --no-pager
  sessions/list    stdout of: loginctl list-sessions --no-legend --no-pager
  sessions/<id>    stdout of: loginctl show-session <id> --no-pager

``--dry-run`` writes the command plan and does not read the host.
``--confirm-live`` runs that plan. ``--offline`` reads a fixture directory.
"""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone


FORMAT = "reef-linux-acceptance-evidence-v1"
STATEMENT = "Passing quota fixtures or offline tests is not native acceptance."
CAPTURE_LIMIT = 262144
GENERATED_AT_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,126}\.service\Z")
SESSION_ID = re.compile(r"[0-9]{1,12}\Z")
DISK_LABEL = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
BOOT_ID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
PROPERTY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*\Z")
USE_PERCENT = re.compile(r"[0-9]+%\Z")

# Published custody figures from this checkout. They are repeated in the report
# so a captured file can be read without the source tree. They are not measurements.
HISTORY_LOGICAL_BYTES = 1073741824
HISTORY_MAX_AGE_SECONDS = 604800
CONVERSATION_DEFAULT_HOST_RESERVE_BYTES = 268435456
CONVERSATION_CLOSEOUT_RESERVE_BYTES = 8388608
RECOVERY_HEADER_BYTES = 1048576
RECOVERY_PART_LIMIT_BYTES = 1048576
RECOVERY_FREE_HEADROOM_BYTES = 8388608
CUSTODY_WINDOW_SECONDS = 2592000
LAYA_MEMORY_MAX_BYTES = 4294967296
LAYA_CPU_QUOTA_PER_SEC_USEC = 2000000
DEFAULT_CORE_UNIT = "reef-core.service"
DEFAULT_LAYA_UNIT = "reef-laya.service"

SHOW_PROPERTIES = (
    "Id", "LoadState", "ActiveState", "SubState", "UnitFileState", "User", "Group",
    "FragmentPath", "NRestarts", "ExecMainPID", "ExecMainStartTimestamp",
    "ExecMainStartTimestampMonotonic", "ActiveEnterTimestamp",
    "ActiveEnterTimestampMonotonic", "Result", "WantedBy", "After", "Requires",
    "MemoryCurrent", "MemoryPeak", "MemoryMax", "MemorySwapCurrent", "MemorySwapMax",
    "CPUQuotaPerSecUSec",
)
SESSION_PROPERTIES = (
    "Id", "Name", "User", "Timestamp", "TimestampMonotonic", "Remote", "Active",
    "State", "Type", "Class", "TTY", "VTNr", "Seat", "Service", "Display",
)
SHOW_KEYS = frozenset(SHOW_PROPERTIES + SESSION_PROPERTIES)
HOST_FILES = {
    "/proc/meminfo": "meminfo",
    "/proc/stat": "proc_stat",
    "/proc/sys/kernel/random/boot_id": "boot_id",
}
CHECKLIST_ITEMS = (
    "boot_before_login",
    "local_graphical_entry",
    "ssh_exclusion",  # SSH cannot start the host's tty1 Xorg session.
    "ssh_x11_manual_entry",
    "remote_desktop_reconnect",
    "window_close_reopen_and_logout",
    "browser_focus_and_missing_browser",
    "chinese_ime",
    "private_and_group_chat",
    "structured_mentions",
    "restart_and_reboot_operations",
    "laya_contention",
    "resource_headroom",
    "logical_history_limits",
    "physical_disk_and_recovery_peaks",
)


def validate_unit(unit):
    if type(unit) is not str or UNIT_NAME.fullmatch(unit) is None:
        raise ValueError("A systemd service unit name is required")
    return unit


def disk_path_allowed(path):
    if type(path) is not str or not path.startswith("/") or path == "/" or path.endswith("/"):
        return False
    if "\x00" in path or "\n" in path:
        return False
    return all(part not in {"", ".", ".."} for part in path.split("/")[1:])


def systemctl_show_command(unit, *, user):
    validate_unit(unit)
    command = ["systemctl"]
    if user:
        command.append("--user")
    command += ["show", unit, "--no-pager"]
    command += ["--property=" + name for name in SHOW_PROPERTIES]
    return command


def loginctl_show_command(session_id):
    if type(session_id) is not str or SESSION_ID.fullmatch(session_id) is None:
        raise ValueError("Invalid session id")
    command = ["loginctl", "show-session", session_id, "--no-pager"]
    command += ["--property=" + name for name in SESSION_PROPERTIES]
    return command


def planned_commands(core_unit, laya_unit, *, include_laya=True, session_ids=(), disk_paths=()):
    """Return the only commands the live collector is allowed to run."""
    commands = [systemctl_show_command(core_unit, user=False)]
    if include_laya:
        commands.append(systemctl_show_command(laya_unit, user=True))
    commands.append(["loginctl", "list-sessions", "--no-legend", "--no-pager"])
    commands.append(["ps", "-eo", "pid=,rss=,etimes=,args="])
    commands.append(["df", "-P", "-B1"])
    for session_id in session_ids:
        commands.append(loginctl_show_command(session_id))
    for path in disk_paths:
        if not disk_path_allowed(path):
            raise ValueError("Refusing disk path")
        commands.append(["du", "-s", "-B1", "-x", "--", path])
    return commands


def command_allowed(argv):
    if not argv or any(type(part) is not str or part == "" or "\x00" in part or "\n" in part for part in argv):
        return False
    if argv[0] == "systemctl":
        user = len(argv) > 1 and argv[1] == "--user"
        rest = argv[2:] if user else argv[1:]
        if len(rest) < 2 or rest[0] != "show":
            return False
        try:
            return argv == systemctl_show_command(rest[1], user=user)
        except ValueError:
            return False
    if argv == ["loginctl", "list-sessions", "--no-legend", "--no-pager"]:
        return True
    if len(argv) >= 3 and argv[0] == "loginctl" and argv[1] == "show-session":
        try:
            return argv == loginctl_show_command(argv[2])
        except ValueError:
            return False
    if argv == ["ps", "-eo", "pid=,rss=,etimes=,args="]:
        return True
    if argv == ["df", "-P", "-B1"]:
        return True
    if argv[:5] == ["du", "-s", "-B1", "-x", "--"] and len(argv) == 6:
        return disk_path_allowed(argv[5])
    return False


def command_environment():
    """Give the read-only commands a path and a user bus, not the caller's secrets."""
    environment = {}
    for key in ("PATH", "HOME", "USER", "LOGNAME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
        if key in os.environ:
            environment[key] = os.environ[key]
    environment["LC_ALL"] = "C"
    return environment


def execute(argv, run):
    """Run one allowlisted command. A failure becomes a missing capture, not a verdict."""
    if not command_allowed(argv):
        raise ValueError("Refusing a command that is not read-only evidence")
    try:
        result = run(argv, check=False, capture_output=True, timeout=5, env=command_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if getattr(result, "returncode", 1) != 0:
        return None
    stdout = result.stdout
    raw = stdout.encode("utf-8") if isinstance(stdout, str) else stdout
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > CAPTURE_LIMIT:
        return None
    try:
        return bytes(raw).decode("utf-8")
    except UnicodeError:
        return None


def read_capture(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Refusing a redirected capture: " + path.name)
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError("Refusing a redirected capture: " + path.name) from error
    try:
        chunks = []
        remaining = CAPTURE_LIMIT + 1
        while remaining:
            block = os.read(descriptor, min(65536, remaining))
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        raw = b"".join(chunks)
    finally:
        os.close(descriptor)
    if len(raw) > CAPTURE_LIMIT:
        raise ValueError("Capture exceeds 262144 bytes: " + path.name)
    try:
        return raw.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("Capture is not UTF-8: " + path.name) from error


def host_file_key(path):
    if path not in HOST_FILES:
        raise ValueError("Refusing to read a path outside the evidence allowlist")
    return HOST_FILES[path]


def read_host_file(path):
    host_file_key(path)
    return read_capture(path)


def parse_uint(value):
    if type(value) is not str or not value.strip().isdigit():
        return None
    return int(value.strip())


# systemd usec_t stops at UINT64_MAX (USEC_INFINITY). A finite quota is below that.
_USEC_INFINITY = 2**64 - 1
_USEC = 1
_MSEC_USEC = 1000 * _USEC
_SEC_USEC = 1000 * _MSEC_USEC
_MINUTE_USEC = 60 * _SEC_USEC
_HOUR_USEC = 60 * _MINUTE_USEC
_DAY_USEC = 24 * _HOUR_USEC
_WEEK_USEC = 7 * _DAY_USEC
# time-util.h: USEC_PER_MONTH is 2629800 seconds (30.4375 days). USEC_PER_YEAR is 365.25 days.
_MONTH_USEC = 2629800 * _SEC_USEC
_YEAR_USEC = 31557600 * _SEC_USEC
_TIMESPAN_SPACE = frozenset(" \t\n\r\v\f")
# Suffix order matches systemd extract_multiplier so "ms" is not read as minutes
# and "usec" is not read as "us" plus leftover text.
_TIMESPAN_SUFFIXES = (
    ("seconds", _SEC_USEC),
    ("second", _SEC_USEC),
    ("sec", _SEC_USEC),
    ("s", _SEC_USEC),
    ("minutes", _MINUTE_USEC),
    ("minute", _MINUTE_USEC),
    ("min", _MINUTE_USEC),
    ("months", _MONTH_USEC),
    ("month", _MONTH_USEC),
    ("M", _MONTH_USEC),
    ("msec", _MSEC_USEC),
    ("ms", _MSEC_USEC),
    ("m", _MINUTE_USEC),
    ("hours", _HOUR_USEC),
    ("hour", _HOUR_USEC),
    ("hr", _HOUR_USEC),
    ("h", _HOUR_USEC),
    ("days", _DAY_USEC),
    ("day", _DAY_USEC),
    ("d", _DAY_USEC),
    ("weeks", _WEEK_USEC),
    ("week", _WEEK_USEC),
    ("w", _WEEK_USEC),
    ("years", _YEAR_USEC),
    ("year", _YEAR_USEC),
    ("y", _YEAR_USEC),
    ("usec", _USEC),
    ("us", _USEC),
    ("μs", _USEC),
    ("µs", _USEC),
)


def _add_usec(total, amount):
    if amount < 0 or total >= _USEC_INFINITY or amount >= _USEC_INFINITY - total:
        return None
    return total + amount


def _parse_systemd_timespan(text):
    """Convert one systemd time span to microseconds. Reject what parse_sec rejects."""
    length = len(text)
    index = 0
    total = 0
    saw_component = False

    def skip(position):
        while position < length and text[position] in _TIMESPAN_SPACE:
            position += 1
        return position

    while True:
        index = skip(index)
        if index >= length:
            return total if saw_component else None
        if text[index] == "-":
            return None
        if text[index] == "+":
            index += 1
            if index >= length or not text[index].isdigit():
                return None
        start = index
        while index < length and text[index].isdigit():
            index += 1
        if index == start:
            return None
        whole = int(text[start:index])
        fraction = ""
        if index < length and text[index] == ".":
            index += 1
            fraction_at = index
            while index < length and text[index].isdigit():
                index += 1
            if index == fraction_at:
                return None
            fraction = text[fraction_at:index]
        after_number = index
        index = skip(index)
        multiplier = _SEC_USEC
        for suffix, factor in _TIMESPAN_SUFFIXES:
            if text.startswith(suffix, index):
                multiplier = factor
                index += len(suffix)
                break
        else:
            if index < length and index == after_number:
                return None
        if whole >= _USEC_INFINITY // multiplier:
            return None
        total = _add_usec(total, whole * multiplier)
        if total is None:
            return None
        scale = multiplier // 10
        for digit in fraction:
            if scale <= 0:
                break
            total = _add_usec(total, (ord(digit) - 48) * scale)
            if total is None:
                return None
            scale //= 10
        saw_component = True


def parse_systemd_usec(value):
    """Parse a ``systemctl show`` microsecond property.

    A bare integer is already microseconds. A systemd time span, including the
    ``2s`` form of ``CPUQuotaPerSecUSec`` for a 200% quota, converts to
    microseconds the way ``parse_sec`` does. ``infinity`` stays unknown.
    """
    if type(value) is not str:
        return None
    text = value.strip()
    if not text or text == "infinity":
        return None
    if text.isdigit():
        number = int(text)
        if number >= _USEC_INFINITY:
            return None
        return number
    return _parse_systemd_timespan(text)


def parse_systemctl_show(text):
    """Keep allowlisted key=value facts from ``systemctl show`` or ``loginctl show-session``.

    Both tools emit the same assignment format. A repeated or malformed line is ambiguous.
    """
    if text is None:
        return {"ambiguous": False, "unavailable": True, "properties": {}}
    properties = {}
    for line in text.splitlines():
        if not line:
            continue
        key, separator, value = line.partition("=")
        if not separator or PROPERTY_NAME.fullmatch(key) is None:
            return {"ambiguous": True, "properties": {}}
        if key not in SHOW_KEYS:
            continue
        if key in properties:
            return {"ambiguous": True, "properties": {}}
        properties[key] = value
    return {"ambiguous": False, "properties": properties}


def parse_meminfo(text):
    unavailable = {"source": "unavailable", "total_bytes": None, "available_bytes": None,
                   "swap_total_bytes": None, "swap_free_bytes": None}
    if text is None:
        return unavailable
    found = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key not in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
            continue
        pieces = value.split()
        if key in found or len(pieces) != 2 or pieces[1] != "kB" or not pieces[0].isdigit():
            return unavailable
        found[key] = int(pieces[0]) * 1024
    if "MemTotal" not in found or "MemAvailable" not in found:
        return unavailable
    return {"source": "proc_meminfo", "total_bytes": found["MemTotal"],
            "available_bytes": found["MemAvailable"],
            "swap_total_bytes": found.get("SwapTotal"), "swap_free_bytes": found.get("SwapFree")}


def parse_df(text):
    """Parse ``df -P -B1``. Mount points may contain spaces; a bad row rejects the whole capture."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    rows = []
    for line in lines[1:]:
        parts = line.split()
        if (len(parts) < 6 or not parts[1].isdigit() or not parts[2].isdigit()
                or not parts[3].isdigit() or USE_PERCENT.fullmatch(parts[4]) is None):
            return None
        rows.append({"filesystem": parts[0], "blocks_1b": int(parts[1]), "used_bytes": int(parts[2]),
                     "available_bytes": int(parts[3]), "use_percent": parts[4],
                     "mount": " ".join(parts[5:])})
    return rows


def _process_kind(args):
    tokens = args.split()
    if "reef.core" in tokens and "serve" in tokens:
        return "core_serve"
    if any(token.replace("\\", "/").rsplit("/", 1)[-1] == "laya_service.py" for token in tokens):
        return "laya_service"
    return None


def classify_processes(text):
    if text is None:
        return {"core_serve_count": None, "laya_service_count": None, "unparsed_lines": None, "rows": []}
    rows = []
    unparsed = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 3)
        if len(parts) < 4 or not all(part.isdigit() for part in parts[:3]):
            unparsed += 1
            continue
        kind = _process_kind(parts[3])
        if kind is None:
            continue
        rows.append({"pid": int(parts[0]), "rss_kib": int(parts[1]), "etimes_seconds": int(parts[2]),
                     "args": parts[3], "kind": kind})
    return {"core_serve_count": sum(row["kind"] == "core_serve" for row in rows),
            "laya_service_count": sum(row["kind"] == "laya_service" for row in rows),
            "unparsed_lines": unparsed, "rows": rows}


def _contains_unit(properties, key, name, *, known):
    if not known or key not in properties:
        return None
    return name in properties[key].split()


def boot_ordering(core, session_shows, *, session_list_observed):
    """Compare Core's monotonic start with logind sessions. Missing evidence stays unknown."""
    known = not core.get("ambiguous") and not core.get("unavailable")
    properties = core.get("properties") or {} if known else {}
    active = properties.get("ActiveState") if known else None
    monotonic = parse_uint(properties.get("ActiveEnterTimestampMonotonic")) if known else None
    session_values = []
    sessions_complete = True
    for session in session_shows:
        if session.get("ambiguous") or session.get("unavailable"):
            sessions_complete = False
            break
        value = parse_uint((session.get("properties") or {}).get("TimestampMonotonic"))
        if value is None:
            sessions_complete = False
            break
        session_values.append(value)
    if not known or monotonic is None or not sessions_complete or not session_values:
        entered_before = None
    else:
        entered_before = all(monotonic < value for value in session_values)
    if not session_list_observed or not sessions_complete:
        count = None
        active_while_absent = None
    else:
        count = len(session_values)
        active_while_absent = None if active is None else active == "active" and count == 0

    def listed(key):
        if not known or key not in properties:
            return None
        return properties[key].split() if properties[key] else []

    return {
        "user": properties.get("User") if known else None,
        "active_state": active,
        "sub_state": properties.get("SubState") if known else None,
        "unit_file_state": properties.get("UnitFileState") if known else None,
        "n_restarts": parse_uint(properties.get("NRestarts")) if known else None,
        "exec_main_pid": parse_uint(properties.get("ExecMainPID")) if known else None,
        "active_enter_monotonic_us": monotonic,
        "wanted_by": listed("WantedBy"),
        "after": listed("After"),
        "requires": listed("Requires"),
        "graphical_target_in_after": _contains_unit(properties, "After", "graphical.target", known=known),
        "graphical_target_in_requires": _contains_unit(properties, "Requires", "graphical.target", known=known),
        "user_session_count": count,
        "active_while_no_user_session": active_while_absent,
        "core_entered_before_observed_user_sessions": entered_before,
        "earliest_user_session_monotonic_us": min(session_values) if session_values and sessions_complete else None,
    }


def _systemd_integer(properties, key):
    """Parse one systemd byte or count property. ``infinity`` and other words stay unknown."""
    if key not in properties:
        return None
    return parse_uint(properties[key])


def _systemd_usec(properties, key):
    """Parse one systemd microsecond property, including a formatted time span."""
    if key not in properties:
        return None
    return parse_systemd_usec(properties[key])


def _room(limit, used):
    if limit is None or used is None:
        return None
    return limit - used


def resource_headroom(memory, core_properties, laya_properties, filesystems, *, laya_unit_load_state=None):
    """Report OS, Core, Laya, and filesystem figures side by side."""
    memory = memory or {"source": "unavailable"}
    core_properties = core_properties or {}
    laya_properties = laya_properties or {}
    available = None
    if filesystems:
        for row in filesystems:
            if row.get("mount") == "/":
                available = row.get("available_bytes")
                break
    measured = memory.get("source") == "proc_meminfo"
    laya_max = _systemd_integer(laya_properties, "MemoryMax")
    laya_current = _systemd_integer(laya_properties, "MemoryCurrent")
    laya_peak = _systemd_integer(laya_properties, "MemoryPeak")
    staging = RECOVERY_HEADER_BYTES + RECOVERY_FREE_HEADROOM_BYTES
    return {
        "acceptance": "not_assessed",
        "os_source": memory.get("source", "unavailable"),
        "os_total_bytes": memory.get("total_bytes") if measured else None,
        "os_available_bytes": memory.get("available_bytes") if measured else None,
        "swap_total_bytes": memory.get("swap_total_bytes") if measured else None,
        "swap_free_bytes": memory.get("swap_free_bytes") if measured else None,
        "core_memory_current_bytes": _systemd_integer(core_properties, "MemoryCurrent"),
        "core_memory_peak_bytes": _systemd_integer(core_properties, "MemoryPeak"),
        "core_memory_max_bytes": _systemd_integer(core_properties, "MemoryMax"),
        "laya_memory_current_bytes": laya_current,
        "laya_memory_peak_bytes": laya_peak,
        "laya_memory_max_bytes": laya_max,
        "laya_memory_headroom_bytes": _room(laya_max, laya_current),
        "laya_memory_peak_headroom_bytes": _room(laya_max, laya_peak),
        "laya_swap_current_bytes": _systemd_integer(laya_properties, "MemorySwapCurrent"),
        "laya_cpu_quota_per_sec_usec": _systemd_usec(laya_properties, "CPUQuotaPerSecUSec"),
        "laya_unit_load_state": laya_unit_load_state,
        "filesystem_available_bytes": available,
        "filesystem_available_minus_maximum_staging_bytes": None,
        "filesystem_available_minus_base_staging_bytes": None if available is None else available - staging,
    }


def published_contract():
    return {
        "history_logical_bytes_per_member": HISTORY_LOGICAL_BYTES,
        "history_maximum_age_seconds": HISTORY_MAX_AGE_SECONDS,
        # Keep the old report fields explicitly unset for existing v1 readers.
        "conversation_physical_ceiling_bytes": None,
        "conversation_filesystem_headroom_bytes": None,
        "conversation_admission": "transaction_and_host_reserves",
        "conversation_default_host_reserve_bytes": CONVERSATION_DEFAULT_HOST_RESERVE_BYTES,
        "conversation_closeout_reserve_bytes": CONVERSATION_CLOSEOUT_RESERVE_BYTES,
        "recovery_plaintext_payload_limit_bytes": None,
        "recovery_critical_payload_limit_bytes": RECOVERY_HEADER_BYTES,
        "recovery_part_limit_bytes": RECOVERY_PART_LIMIT_BYTES,
        "recovery_chat_part_limit_bytes": RECOVERY_PART_LIMIT_BYTES,
        "recovery_free_headroom_bytes": RECOVERY_FREE_HEADROOM_BYTES,
        "recovery_staging_free_for_maximum_plaintext_bytes": None,
        "recovery_staging_base_bytes": RECOVERY_HEADER_BYTES + RECOVERY_FREE_HEADROOM_BYTES,
        "external_backup_required": False,
        "external_checkpoint_cap": None,
        "external_rotation": "prospective_preauthorization_required",
        "external_coverage_points": {"hourly": 24, "daily": 7, "weekly": 4},
        "custody_window_seconds": CUSTODY_WINDOW_SECONDS,
        "handoff_frees_capacity": False,
        "retention_frees_capacity": False,
        "physical_disposal": "uncovered",
        "published_laya_memory_max_bytes": LAYA_MEMORY_MAX_BYTES,
        "published_laya_cpu_quota_per_sec_usec": LAYA_CPU_QUOTA_PER_SEC_USEC,
        "published_laya_swap_max_bytes": 0,
    }


def parse_btime(text):
    if type(text) is not str:
        return None
    found = None
    for line in text.splitlines():
        if not line.startswith("btime "):
            continue
        if found is not None:
            return None
        parts = line.split()
        if len(parts) != 2 or not parts[1].isdigit():
            return None
        found = int(parts[1])
    return found


def parse_boot_id(text):
    if type(text) is not str:
        return None
    value = text.strip()
    if BOOT_ID_TEXT.fullmatch(value) is None:
        return None
    return value


def parse_du_tsv(text):
    rows = []
    seen = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        label, separator, size = line.partition("\t")
        if (not separator or DISK_LABEL.fullmatch(label) is None or not size.isdigit() or label in seen):
            raise ValueError("Invalid disk-usage capture")
        seen.add(label)
        rows.append({"label": label, "bytes": int(size)})
    return rows


def parse_du_stdout(text):
    if type(text) is not str or not text.strip():
        return None
    size = text.strip().split()[0]
    if not size.isdigit():
        return None
    return int(size)


def session_ids(text):
    """Return session ids, None when the list was not collected, or 'ambiguous'."""
    if text is None:
        return None
    found = []
    for line in text.splitlines():
        if not line.strip():
            continue
        token = line.split()[0]
        if SESSION_ID.fullmatch(token) is None:
            return "ambiguous"
        found.append(token)
    return found


def boot_comparison(prior, current):
    def field(report, section, name, kind):
        body = report.get(section)
        value = body.get(name) if type(body) is dict else None
        return value if type(value) is kind else None

    before, after = field(prior, "boot", "boot_id", str), field(current, "boot", "boot_id", str)
    return {
        "acceptance": "not_assessed",
        "prior_boot_id": before,
        "boot_id": after,
        "boot_id_changed": None if before is None or after is None else before != after,
        "prior_exec_main_pid": field(prior, "ordering", "exec_main_pid", int),
        "exec_main_pid": field(current, "ordering", "exec_main_pid", int),
        "prior_core_serve_count": field(prior, "processes", "core_serve_count", int),
        "core_serve_count": field(current, "processes", "core_serve_count", int),
    }


def _checklist():
    return {item: "not_assessed" for item in CHECKLIST_ITEMS}


def _envelope(generated_at, mode):
    return {
        "format": FORMAT,
        "generated_at": generated_at,
        "mode": mode,
        "native_acceptance": False,
        "statement": STATEMENT,
        "provider_calls": "none",
        "reef_mutation": "none",
        "reef_database_opened": False,
        "acceptance": "not_assessed",
        "checklist": _checklist(),
    }


def _unit_load_state(parsed):
    """Return the unit LoadState, or why the capture cannot be read.

    ``unavailable`` means the show output was missing. ``not-found`` is systemd's
    LoadState for a unit that is not installed.
    """
    if parsed.get("unavailable"):
        return "unavailable"
    if parsed.get("ambiguous"):
        return "ambiguous"
    state = (parsed.get("properties") or {}).get("LoadState")
    if not state:
        return None
    return state


def _unit_view(parsed):
    state = _unit_load_state(parsed)
    if parsed.get("unavailable"):
        return {"unavailable": True, "load_state": state}
    if parsed.get("ambiguous"):
        return {"ambiguous": True, "load_state": state}
    return {
        "ambiguous": False,
        "unavailable": state == "not-found",
        "load_state": state,
        "properties": dict(parsed.get("properties") or {}),
    }


def assemble(captured, *, generated_at, mode, core_unit, laya_unit, commands, disk_rows=None):
    core = (parse_systemctl_show(captured["units"].get(core_unit))
            if captured["units"].get(core_unit) is not None
            else {"ambiguous": False, "unavailable": True, "properties": {}})
    laya = (parse_systemctl_show(captured["units"].get(laya_unit))
            if captured["units"].get(laya_unit) is not None
            else {"ambiguous": False, "unavailable": True, "properties": {}})
    state = session_ids(captured.get("session_list"))
    shows = []
    ids = None
    ambiguous = state == "ambiguous"
    observed = False
    if isinstance(state, list):
        parsed_shows = []
        complete = True
        for session_id in state:
            text = captured.get("sessions", {}).get(session_id)
            parsed = (parse_systemctl_show(text) if text is not None
                      else {"ambiguous": False, "unavailable": True, "properties": {}})
            if parsed.get("ambiguous") or parsed.get("unavailable"):
                complete = False
                break
            parsed_shows.append(parsed)
        if complete:
            observed = True
            ids = state
            shows = parsed_shows
        else:
            ambiguous = True
    memory = parse_meminfo(captured.get("meminfo"))
    filesystems = None if captured.get("df") is None else parse_df(captured.get("df"))
    core_properties = {} if core.get("ambiguous") or core.get("unavailable") else core.get("properties") or {}
    laya_properties = {} if laya.get("ambiguous") or laya.get("unavailable") else laya.get("properties") or {}
    if disk_rows is None:
        disk_rows = ([] if captured.get("du") is None else [
            {"label": row["label"], "bytes": row["bytes"], "path": None}
            for row in parse_du_tsv(captured["du"])])
    report = _envelope(generated_at, mode)
    report.update({
        "boot": {"boot_id": parse_boot_id(captured.get("boot_id")),
                 "btime_unix": parse_btime(captured.get("proc_stat"))},
        "ordering": boot_ordering(core, shows, session_list_observed=observed),
        "processes": classify_processes(captured.get("processes")),
        "units": {core_unit: _unit_view(core), laya_unit: _unit_view(laya)},
        "sessions": {"list_observed": captured.get("session_list") is not None,
                     "ambiguous": ambiguous, "ids": ids,
                     "details": {session_id: {"properties": show["properties"]}
                                 for session_id, show in zip(ids or [], shows)}},
        "filesystems": filesystems,
        "disk_usage": disk_rows,
        "headroom": resource_headroom(
            memory, core_properties, laya_properties, filesystems,
            laya_unit_load_state=_unit_load_state(laya)),
        "contract": published_contract(),
        "history": {"per_member_logical_bytes": HISTORY_LOGICAL_BYTES,
                    "maximum_age_seconds": HISTORY_MAX_AGE_SECONDS,
                    "observed_member_usage_bytes": None, "usage_source": "not_read"},
        "commands": list(commands),
    })
    return report


def report_from_offline(directory, generated_at, core_unit=DEFAULT_CORE_UNIT, laya_unit=DEFAULT_LAYA_UNIT):
    directory = Path(directory)
    try:
        info = directory.lstat()
    except OSError as error:
        raise ValueError("Offline fixture directory is required") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("Offline fixture directory is required")
    validate_unit(core_unit)
    validate_unit(laya_unit)
    captured = {
        "boot_id": read_capture(directory / "boot_id"),
        "proc_stat": read_capture(directory / "proc_stat"),
        "meminfo": read_capture(directory / "meminfo"),
        "df": read_capture(directory / "df"),
        "processes": read_capture(directory / "processes"),
        "du": read_capture(directory / "du.tsv"),
        "session_list": read_capture(directory / "sessions" / "list"),
        "units": {
            core_unit: read_capture(directory / "units" / core_unit),
            laya_unit: read_capture(directory / "units" / laya_unit),
        },
        "sessions": {},
    }
    state = session_ids(captured["session_list"])
    if isinstance(state, list):
        for session_id in state:
            captured["sessions"][session_id] = read_capture(directory / "sessions" / session_id)
    return assemble(captured, generated_at=generated_at, mode="offline", core_unit=core_unit,
                    laya_unit=laya_unit, commands=[])


def capture_live(*, run, read_file, generated_at, core_unit=DEFAULT_CORE_UNIT, laya_unit=DEFAULT_LAYA_UNIT,
                 include_laya=True, disk=()):
    commands = []

    def run_allowed(argv):
        commands.append(list(argv))
        return execute(argv, run)

    for label, path in disk:
        if DISK_LABEL.fullmatch(label) is None or not disk_path_allowed(path):
            raise ValueError("Refusing disk path")
    paths = [path for _label, path in disk]
    initial = planned_commands(core_unit, laya_unit, include_laya=include_laya)
    outputs = [run_allowed(command) for command in initial]
    cursor = 0
    captured = {
        "boot_id": read_file("/proc/sys/kernel/random/boot_id"),
        "proc_stat": read_file("/proc/stat"),
        "meminfo": read_file("/proc/meminfo"),
        "units": {core_unit: outputs[cursor]},
        "sessions": {},
        "du": None,
    }
    cursor += 1
    if include_laya:
        captured["units"][laya_unit] = outputs[cursor]
        cursor += 1
    else:
        captured["units"][laya_unit] = None
    captured["session_list"] = outputs[cursor]
    captured["processes"] = outputs[cursor + 1]
    captured["df"] = outputs[cursor + 2]
    state = session_ids(captured["session_list"])
    follow_ids = state if isinstance(state, list) else ()
    follow = planned_commands(core_unit, laya_unit, include_laya=include_laya,
                              session_ids=follow_ids, disk_paths=paths)
    follow_outputs = [run_allowed(command) for command in follow[len(initial):]]
    for session_id, text in zip(follow_ids, follow_outputs):
        captured["sessions"][session_id] = text
    disk_outputs = follow_outputs[len(follow_ids):]
    disk_rows = [{"label": label, "bytes": parse_du_stdout(text), "path": path}
                 for (label, path), text in zip(disk, disk_outputs)]
    return assemble(captured, generated_at=generated_at, mode="live", core_unit=core_unit,
                    laya_unit=laya_unit, commands=commands, disk_rows=disk_rows)


def dry_run_report(generated_at, core_unit, laya_unit, *, include_laya=True, disk_paths=()):
    report = _envelope(generated_at, "dry-run")
    report["commands"] = planned_commands(core_unit, laya_unit, include_laya=include_laya,
                                          disk_paths=disk_paths)
    return report


def render_report(report):
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def load_prior(path):
    text = read_capture(path)
    if text is None:
        raise ValueError("Prior report is unavailable")
    try:
        report = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError("Prior report is not JSON") from error
    if type(report) is not dict or report.get("format") != FORMAT:
        raise ValueError("Prior report is not a Linux acceptance evidence file")
    return report


def _inside(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
    except ValueError:
        return False
    return True


def write_report(path, report):
    path = Path(path)
    parent = path.parent
    if parent.is_symlink() or not parent.is_dir():
        raise ValueError("Report directory is unavailable")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError as error:
        raise ValueError("Report already exists") from error
    try:
        os.fchmod(descriptor, 0o600)
        os.write(descriptor, render_report(report).encode("utf-8"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def confirm_disk_directory(path):
    if not disk_path_allowed(path):
        raise ValueError("Refusing disk path")
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("Disk path must be a real directory")


def parse_disk_argument(value):
    label, separator, path = value.partition("=")
    if not separator or DISK_LABEL.fullmatch(label) is None or not disk_path_allowed(path):
        raise ValueError("disk-path must be label=/absolute/directory")
    return label, path


def _generated_at(value):
    generated = value or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if GENERATED_AT_TEXT.fullmatch(generated) is None:
        raise ValueError("generated-at must be YYYY-MM-DDTHH:MM:SSZ")
    return generated


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", type=Path, help="Read a fixture directory instead of the host.")
    parser.add_argument("--dry-run", action="store_true", help="Write the read-only command plan and do not run it.")
    parser.add_argument("--confirm-live", action="store_true",
                        help="Read this host with the fixed command plan. Does not change Reef.")
    parser.add_argument("--output", type=Path, required=True, help="New report file. An existing file is left untouched.")
    parser.add_argument("--generated-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ. The clock is used when omitted.")
    parser.add_argument("--core-unit", default=DEFAULT_CORE_UNIT)
    parser.add_argument("--laya-unit", default=DEFAULT_LAYA_UNIT)
    parser.add_argument("--no-laya", action="store_true", help="Do not query a user Laya unit.")
    parser.add_argument("--disk-path", action="append", default=[], metavar="LABEL=PATH",
                        help="Read-only du of one real directory. Repeat for each label.")
    parser.add_argument("--prior", type=Path, help="Earlier evidence report to compare by boot id.")
    args = parser.parse_args(argv)
    if (args.offline is not None) + bool(args.dry_run) + bool(args.confirm_live) != 1:
        parser.error("Choose exactly one of --offline, --dry-run, or --confirm-live")
    try:
        generated = _generated_at(args.generated_at)
        validate_unit(args.core_unit)
        validate_unit(args.laya_unit)
        if args.dry_run:
            if args.prior is not None:
                raise ValueError("--dry-run does not read a prior report")
            paths = [parse_disk_argument(value)[1] for value in args.disk_path]
            report = dry_run_report(generated, args.core_unit, args.laya_unit,
                                    include_laya=not args.no_laya, disk_paths=paths)
        elif args.offline is not None:
            if args.disk_path:
                raise ValueError("--offline reads disk figures from du.tsv, not --disk-path")
            if _inside(args.output, args.offline):
                raise ValueError("Refusing to write the report inside the fixture directory")
            report = report_from_offline(args.offline, generated_at=generated, core_unit=args.core_unit,
                                         laya_unit=args.laya_unit)
            if args.prior is not None:
                report["boot_comparison"] = boot_comparison(load_prior(args.prior), report)
        else:
            disk = []
            for value in args.disk_path:
                label, path = parse_disk_argument(value)
                confirm_disk_directory(path)
                disk.append((label, path))
            report = capture_live(run=lambda argv, **kwargs: subprocess.run(argv, **kwargs),
                                  read_file=read_host_file, generated_at=generated,
                                  core_unit=args.core_unit, laya_unit=args.laya_unit,
                                  include_laya=not args.no_laya, disk=disk)
            if args.prior is not None:
                report["boot_comparison"] = boot_comparison(load_prior(args.prior), report)
        write_report(args.output, report)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())

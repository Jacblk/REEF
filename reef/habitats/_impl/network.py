"""Core's fixed Linux host-port reservations for QEMU user networking."""

import errno
import os
from pathlib import Path
import socket
import time

from reef._foundation import safe_directory, trusted_ancestors
from reef.habitats.contracts import PORTS_PER_MEMBER


# A saved assignment may still occupy any aligned block from 1024 through 65408.
_BLOCKS = range(1024, 65536, PORTS_PER_MEMBER)
# New claims stay inside registered ports 1024-49151. 49024 + 127 = 49151.
_ALLOCATABLE = range(1024, 49152, PORTS_PER_MEMBER)
_BASE_DESCRIPTORS = 2 * PORTS_PER_MEMBER + 128


LEGACY_WIDTH = 1024


def blocks(first, width):
    """Represent each historical reservation in whole current-size blocks."""
    if (type(width) is not int or width not in (LEGACY_WIDTH, PORTS_PER_MEMBER)
            or type(first) is not int or first not in _BLOCKS or first % width or first + width > 65536):
        raise ValueError("habitat_ports_unavailable")
    return range(first, first + width, PORTS_PER_MEMBER)


class Exhausted(ValueError):
    """A complete host observation found no usable whole block."""


def _ephemeral_range():
    try:
        fields = Path("/proc/sys/net/ipv4/ip_local_port_range").read_text(encoding="ascii").split()
        if len(fields) == 2 and all(field.isdecimal() for field in fields):
            low, high = map(int, fields)
            if 1 <= low <= high <= 65535:
                return low, high
    except (OSError, ValueError):
        pass
    raise ValueError("habitat_ports_unavailable")


def _overlaps(first, low, high):
    return first <= high and first + PORTS_PER_MEMBER > low


def allocate_ports(occupied, *, busy=(), probe=False):
    """Choose the highest free 128-port block inside 1024-49151."""
    reservations = set()
    for first in occupied:
        if type(first) is not int or first not in _BLOCKS or first in reservations:
            raise ValueError("habitat_ports_unavailable")
        reservations.add(first)
    ephemeral = _ephemeral_range()
    unavailable = reservations | busy_blocks(busy)
    for first in reversed(_ALLOCATABLE):
        if first not in unavailable and not _overlaps(first, *ephemeral):
            if not probe or block_bindable(first):
                return first
    raise Exhausted("habitat_ports_unavailable")


def validate_ports(first, width=PORTS_PER_MEMBER):
    """Recheck a saved assignment against today's host settings without moving it."""
    ephemeral = _ephemeral_range()
    if any(_overlaps(block, *ephemeral) for block in blocks(first, width)):
        raise ValueError("habitat_ports_unavailable")


def _local_port(line):
    address = line.split(None, 2)[1]
    return int(address.split(":")[1], 16)


def bound_ports():
    """Include local TCP and UDP bindings, regardless of address or connection phase."""
    occupied = set()
    for name in ("tcp", "udp", "tcp6", "udp6"):
        try:
            with (Path("/proc/net") / name).open(encoding="ascii") as table:
                next(table)  # Column names
                for line in table:
                    port = _local_port(line)
                    if not 0 <= port <= 65535:
                        raise ValueError("Invalid local port")
                    occupied.add(port)
        except FileNotFoundError:
            if name.endswith("6"):  # IPv6 support is optional on the host.
                continue
            raise ValueError("habitat_ports_unavailable") from None
        except (OSError, ValueError, StopIteration, IndexError) as exc:
            raise ValueError("habitat_ports_unavailable") from exc
    return occupied


def busy_blocks(ports):
    return {port - port % PORTS_PER_MEMBER for port in ports if port >= 1024}


def block_bindable(first):
    """TCP sockets bound before listen can be absent from both Linux tables.

    Never listen, connect or retain these probes. Kernel UDP bindings are
    already visible in the UDP tables. A later QEMU bind is still decisive.
    """
    families = [(socket.AF_INET, "0.0.0.0")]
    if socket.has_ipv6 and Path("/proc/net/tcp6").exists():
        families.append((socket.AF_INET6, "::"))
    try:
        for port in range(first, first + PORTS_PER_MEMBER):
            for family, address in families:
                with socket.socket(family, socket.SOCK_STREAM) as candidate:
                    candidate.bind((address, port))
        return True
    except OSError as exc:
        if exc.errno in {errno.EADDRINUSE, errno.EACCES}:
            return False
        raise ValueError("habitat_ports_unavailable") from exc


def check_ports_free(first, width=PORTS_PER_MEMBER):
    busy = busy_blocks(bound_ports())
    if any(block in busy or not block_bindable(block) for block in blocks(first, width)):
        raise ValueError("habitat_ports_in_use")


def preflight(first, data_disks=0, width=PORTS_PER_MEMBER):
    validate_ports(first, width)
    check_descriptors(data_disks, width)
    check_ports_free(first, width)


def descriptor_limit():
    import resource
    soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    return None if soft == resource.RLIM_INFINITY else soft


def check_descriptors(data_disks=0, width=PORTS_PER_MEMBER):
    if type(width) is not int or width not in (LEGACY_WIDTH, PORTS_PER_MEMBER):
        raise ValueError("habitat_ports_unavailable")
    required = width * 2 + 128 + data_disks
    limit = descriptor_limit()
    if limit is not None and limit < required:
        raise ValueError("qemu_file_limit_too_low")
    return required


_SYSTEM_PORTS = Path("/var/lib/reef-qemu-ports")


def _desktop_directory():
    # HOME and XDG_DATA_HOME can differ across launches or Core profiles.
    # A stopped guest must keep the same reservation in every process.
    try:
        import pwd
        home = Path(pwd.getpwuid(os.geteuid()).pw_dir)
    except (ImportError, KeyError):
        raise ValueError("habitat_port_catalog_unavailable") from None
    if not home.is_absolute():
        raise ValueError("habitat_port_catalog_unavailable")
    return home / ".reef-qemu-ports"


def desktop_catalog_available(*, initialize=False):
    """Only a new desktop install may create the account-wide catalog root."""
    try:
        if initialize and not os.path.lexists(_SYSTEM_PORTS):
            path = _desktop_directory()
            home = safe_directory(path.parent)
            trusted_ancestors(home)
            if home.stat().st_uid != os.geteuid():
                return False
            path.mkdir(mode=0o700, exist_ok=True)
        host_directory()
    except (OSError, ValueError):
        return False
    return True


def host_directory():
    """One owner-private catalog for profiles in the same Linux network namespace."""
    # A temporary directory can disappear during a long shutdown. A private
    # directory per service can hide another profile's stopped reservations.
    if os.path.lexists(_SYSTEM_PORTS):
        root = safe_directory(_SYSTEM_PORTS)
    else:
        root = safe_directory(_desktop_directory())
        trusted_ancestors(root)
    info = root.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("habitat_port_catalog_unavailable")
    return root / str(os.stat("/proc/self/ns/net").st_ino)


def capacity(assigned, *, exhaustive=False):
    """Estimate free blocks and verify the next one. A full bind inventory is opt-in."""
    if type(exhaustive) is not bool:
        raise ValueError("Invalid port capacity mode")
    ephemeral = _ephemeral_range()
    eligible = {first for first in _ALLOCATABLE if not _overlaps(first, *ephemeral)}
    # Blocks above 49151 can remain assigned. They are outside eligible and are not ephemeral.
    retained = {first for first in _BLOCKS if not _overlaps(first, *ephemeral)}
    claimed = set(assigned)
    busy = busy_blocks(bound_ports())
    available = eligible - claimed - busy
    verified = tested = 0
    for first in sorted(available, reverse=True):
        tested += 1
        if block_bindable(first):
            verified += 1
            if not exhaustive:
                break
        else:
            available.remove(first)
            busy.add(first)
    required = _BASE_DESCRIPTORS
    limit = descriptor_limit()
    reason = ("qemu_file_limit_too_low" if limit is not None and limit < required
              else None if available else "habitat_ports_exhausted")
    return {"ports_per_member": PORTS_PER_MEMBER, "eligible_blocks": len(eligible),
            "availability_basis": "bind_probes" if verified == len(available) else "table_estimate",
            "observed_at_ns": time.time_ns(), "probed_blocks": tested, "verified_available_blocks": verified,
            "ephemeral_range": list(ephemeral), "assigned_blocks": len(claimed),
            "assigned_in_ephemeral": len(claimed - retained),
            "busy_unassigned_blocks": len(eligible & busy - claimed),
            "available_blocks": len(available), "next_block": max(available, default=None),
            "required_descriptors": required, "descriptor_limit": limit, "reason": reason}

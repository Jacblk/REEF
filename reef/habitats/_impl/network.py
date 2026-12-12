"""Core's fixed Linux host-port reservations for QEMU user networking."""

from pathlib import Path

from reef.habitats.contracts import PORTS_PER_MEMBER


_BLOCKS = range(1024, 65536, PORTS_PER_MEMBER)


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


def allocate_ports(occupied):
    """Choose a whole aligned block under the caller's allocation transaction."""
    reservations = set()
    for first in occupied:
        if type(first) is not int or first not in _BLOCKS or first in reservations:
            raise ValueError("habitat_ports_unavailable")
        reservations.add(first)
    ephemeral = _ephemeral_range()
    for first in _BLOCKS:
        if first not in reservations and not _overlaps(first, *ephemeral):
            return first
    raise ValueError("habitat_ports_unavailable")


def validate_ports(first):
    """Recheck a saved assignment against today's host settings without moving it."""
    if type(first) is not int or first not in _BLOCKS or _overlaps(first, *_ephemeral_range()):
        raise ValueError("habitat_ports_unavailable")


def _local_port(line):
    address = line.split(None, 2)[1]
    return int(address.split(":")[1], 16)


def check_ports_free(first):
    """Catch local conflicts before intent. Only QEMU's binds can settle the race."""
    block = range(first, first + PORTS_PER_MEMBER)
    for name in ("tcp", "udp", "tcp6", "udp6"):
        try:
            with (Path("/proc/net") / name).open(encoding="ascii") as table:
                next(table)  # Column names
                busy = any(_local_port(line) in block for line in table)
        except FileNotFoundError:
            if name.endswith("6"):  # IPv6 support is optional on the host.
                continue
            raise ValueError("habitat_ports_unavailable") from None
        except (OSError, ValueError, StopIteration, IndexError) as exc:
            raise ValueError("habitat_ports_unavailable") from exc
        if busy:
            raise ValueError("habitat_ports_in_use")

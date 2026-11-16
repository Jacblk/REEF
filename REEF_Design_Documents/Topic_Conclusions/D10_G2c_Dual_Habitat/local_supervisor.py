"""Reef-side decision policy for one dual-Habitat branch.

The trusted local adapter must register each paused child, hold both original
pidfds, validate KVM and guest challenges, and authenticate the grant and input
channels before constructing these values. A registration digest covers the
trial, instance/guest boot, PID/start ticks, UID, executable, cgroup, work
device/inode, private serial endpoint and held-handle identity. The adapter
must keep collecting raw records and guard against record/handle substitution.

Times are integer nanoseconds from one Reef monotonic clock in one boot. Feed
events serially. The source attests to continuous management-event coverage,
including alternate paths, through each decision boundary. The B identity
check reads the original held handle independently of the B work sampler.
No method waits for B I/O or runs an OS command. Only the bound local executor
may execute a returned dispatch. A restart invalidates
this policy instance; the receiver must enforce single-use grants durably.
"""

import re
from dataclasses import dataclass


SECOND = 1_000_000_000
# Proposed maximum age of an A QMP query at the local action boundary.
# The adapter must issue separate request IDs at decision and actual dispatch.
QMP_MAX_AGE_NS = 250_000_000
PANIC = re.compile(rb"(?:\[\s*\d+(?:\.\d+)?\]\s*)?Kernel panic - not syncing: "
                   rb"Attempted to kill init! exitcode=0x00000200\r?\n?")


class Refused(ValueError):
    """The caller must retain the first refusal and use its separate rescue path."""


@dataclass(frozen=True)
class Child:
    registration_sha256: str
    pid: int
    start_ticks: int
    guest_boot: str
    serial: str
    nonce: str


@dataclass(frozen=True)
class Session:
    reef_boot: str
    client_address: str
    client_port: int
    server_address: str
    server_port: int
    worker_pid: int
    worker_start_ticks: int
    connection_id: str


@dataclass(frozen=True)
class Grant:
    trial: str
    grant_id: str
    branch: str
    target: Child
    expires_ns: int


@dataclass(frozen=True)
class Closure:
    session: Session
    disconnect_ns: int
    worker_end_ns: int
    transport_end_ns: int
    forwards_closed_ns: int
    inventory_clear: bool
    cursor: str


@dataclass(frozen=True)
class Coverage:
    session: Session
    start_ns: int
    end_ns: int
    from_cursor: str
    to_cursor: str
    uninterrupted: bool
    management_absent: bool


@dataclass(frozen=True)
class HeldGuests:
    a: Child
    b: Child
    a_pidfd_live: bool
    b_pidfd_live: bool


@dataclass(frozen=True)
class Intent:
    action: str
    grant: Grant
    decided_ns: int

    def injection_bytes(self):
        if self.action != "inject":
            raise ValueError("Only the injection action carries an A serial command")
        return ("REJECT-FOR-G2C " + self.grant.target.nonce + "\n").encode("ascii")


@dataclass(frozen=True)
class QmpStatus:
    target: Child
    request_id: str
    requested_ns: int
    observed_ns: int
    running: bool
    status: str


class Supervisor:
    def __init__(self, grant, a, b, session, branch_start_ns, joint_healthy_since_ns,
                 verified_healthy_archive=None):
        self.phase = "armed"
        self.grant, self.a, self.b, self.session = grant, a, b, session
        self.branch_start, self.healthy_since = branch_start_ns, joint_healthy_since_ns
        self.last_ns = branch_start_ns
        self.intent = None
        self.qmp_ids = set()
        self.injection_ns = self.panic_ns = self.dispatch_ns = None
        self.require(grant.branch in ("healthy", "panic") and grant.target == a and
                     bool(grant.trial and grant.grant_id), "invalid branch or A grant")
        # The admission adapter verifies all healthy verdicts and archive members.
        self.require(grant.branch != "panic" or (isinstance(verified_healthy_archive, str)
                     and re.fullmatch(r"[0-9a-f]{64}", verified_healthy_archive)),
                     "verified passing dual healthy control reference required")
        self.require(0 <= branch_start_ns <= joint_healthy_since_ns < grant.expires_ns,
                     "invalid branch clock or grant lifetime")
        self.require(all((session.reef_boot, session.connection_id, session.client_address,
                          session.server_address)) and min(session.worker_pid,
                          session.worker_start_ticks) > 0 and
                     all(0 < p <= 65535 for p in (session.server_port, session.client_port)),
                     "incomplete SSH transport identity")
        for child in (a, b):
            self.require(re.fullmatch(r"[0-9a-f]{64}", child.registration_sha256) and
                         child.pid > 0 and child.start_ticks > 0 and child.guest_boot and
                         child.serial and re.fullmatch(r"[0-9a-f]{32}", child.nonce),
                         "incomplete child registration")
        self.require(a.pid != b.pid and a.registration_sha256 != b.registration_sha256 and
                     a.serial != b.serial and a.nonce != b.nonce and
                     len({a.guest_boot, b.guest_boot, session.reef_boot}) == 3,
                     "overlapping child or boot identity")

    def require(self, ok, message):
        if not ok:
            self.phase = "refused"
            raise Refused(message)

    def _time(self, now):
        self.require(self.phase not in ("refused", "sealed"), "branch closed")
        self.require(type(now) is int and self.last_ns <= now <= self.branch_start + 240 * SECOND,
                     "event reordered or branch watchdog exceeded")
        if self.phase == "awaiting_panic":
            self.require(now <= self.injection_ns + 8 * SECOND, "A panic deadline exceeded")
        if self.panic_ns is not None and self.phase in ("awaiting_dispatch", "awaiting_exit"):
            self.require(now <= self.panic_ns + 15 * SECOND, "A panic-to-exit deadline exceeded")
        if self.phase == "awaiting_exit":
            self.require(now <= self.dispatch_ns + 15 * SECOND, "A stop-to-exit deadline exceeded")
        self.last_ns = now

    def close_setup(self, observed):
        times = (observed.disconnect_ns, observed.worker_end_ns,
                 observed.transport_end_ns, observed.forwards_closed_ns)
        self.require(self.phase == "armed" and observed.session == self.session and
                     observed.inventory_clear is True and bool(observed.cursor),
                     "setup closure identity, inventory or cursor differs")
        self.require(all(type(t) is int for t in times) and
                     self.healthy_since + 10 * SECOND <= observed.disconnect_ns and
                     min(times) >= self.branch_start, "invalid closure or joint baseline")
        self.closed_ns = max(times)
        self._time(self.closed_ns)
        self.covered_until, self.cursor = self.closed_ns, observed.cursor
        self.phase = "offline"

    def observe(self, span):
        self.require(self.phase not in ("armed", "sealed", "refused") and
                     span.session == self.session and span.start_ns == self.covered_until and
                     span.from_cursor == self.cursor and bool(span.to_cursor) and
                     span.uninterrupted is True and span.management_absent is True,
                     "offline coverage gap, reconnect or identity change")
        self._time(span.end_ns)
        self.covered_until, self.cursor = span.end_ns, span.to_cursor

    def _covered(self, now):
        self._time(now)
        self.require(self.phase != "armed" and now == self.covered_until,
                     "offline evidence missing at event")

    def _action_gate(self, now, guests):
        self._covered(now)
        self.require(self.closed_ns + 5 * SECOND <= now < self.grant.expires_ns,
                     "offline dwell incomplete or grant expired")
        self.require(guests.a == self.a and guests.b == self.b and
                     guests.a_pidfd_live is True and guests.b_pidfd_live is True,
                     "registered A or independent B handle differs or exited")

    def _require_running(self, now, qmp, earliest):
        """The adapter matches the exact QMP reply ID on A's retained connection."""
        self.require(isinstance(qmp, QmpStatus) and qmp.target == self.a and
                     isinstance(qmp.request_id, str) and 0 < len(qmp.request_id) <= 128 and
                     qmp.request_id not in self.qmp_ids and type(qmp.requested_ns) is int and
                     type(qmp.observed_ns) is int and earliest <= qmp.requested_ns <=
                     qmp.observed_ns <= now and now - qmp.requested_ns <= QMP_MAX_AGE_NS and
                     qmp.running is True and qmp.status == "running",
                     "fresh A running QMP response required")
        self.qmp_ids.add(qmp.request_id)

    def release(self, now, guests, qmp=None):
        """Called by the prebound local trigger after the offline dwell."""
        self.require(self.phase == "offline", "branch trigger unavailable")
        self._action_gate(now, guests)
        self._require_running(now, qmp, self.closed_ns + 5 * SECOND)
        action = "stop" if self.grant.branch == "healthy" else "inject"
        self.intent = Intent(action, self.grant, now)
        self.phase = "awaiting_dispatch"
        return self.intent

    def begin_dispatch(self, now, intent, guests, qmp=None):
        """Last check at the endpoint immediately before a one-shot local call.

        The adapter journals the actual attempt, acknowledgement and any error.
        A returned intent alone records no side effect.
        """
        self.require(self.phase == "awaiting_dispatch" and intent == self.intent,
                     "unexpected or replayed dispatch")
        self._action_gate(now, guests)
        if self.grant.branch == "healthy" or intent.action == "inject":
            self._require_running(now, qmp, intent.decided_ns)
        if intent.action == "inject":
            self.phase = "writing_injection"
        else:
            self.dispatch_ns = now
            self.phase = "awaiting_exit"
        return intent

    def injection_written(self, now, source, serial_offset, payload, bytes_written):
        """Record delivery and the next raw A serial byte at that boundary.

        The adapter drains earlier complete lines and correlates read/write order
        on the same recorder. It uses one bounded, nonblocking write, abandoning
        an expired grant before issuing it. A partial, uncertain or late delivery
        invalidates the graded branch; preserve the attempt and use only the
        independent closeout. Never retry the injection.
        """
        self.require(self.phase == "writing_injection" and source == self.a and
                     type(serial_offset) is int and serial_offset >= 0,
                     "unexpected injection delivery or target")
        self._covered(now)
        self.require(now < self.grant.expires_ns, "grant expired before injection delivery")
        self.require(isinstance(payload, bytes) and payload == self.intent.injection_bytes() and
                     type(bytes_written) is int and bytes_written == len(payload),
                     "partial, uncertain or substituted A serial injection")
        self.injection_ns = now
        self.serial_offset = serial_offset
        self.phase = "awaiting_panic"

    def serial_line(self, now, guests, source, offset, line):
        """Pass each complete line from the authenticated A stream after injection."""
        self.require(self.phase == "awaiting_panic" and source == self.a,
                     "unexpected panic phase or serial source")
        self.require(offset == self.serial_offset and isinstance(line, bytes) and
                     line.endswith(b"\n") and b"\n" not in line[:-1],
                     "missing, stale or incomplete serial bytes")
        self.serial_offset += len(line)
        self._action_gate(now, guests)
        self.require(self.injection_ns < now <= self.injection_ns + 8 * SECOND,
                     "serial panic outside injection window")
        if not PANIC.fullmatch(line):
            return None
        self.panic_ns = now
        self.intent = Intent("stop", self.grant, now)
        self.phase = "awaiting_dispatch"
        return self.intent

    def exited(self, now, guests):
        self.require(self.phase == "awaiting_exit", "unexpected pidfd exit")
        self._covered(now)
        self.require(guests.a == self.a and guests.a_pidfd_live is False and
                     guests.b == self.b and guests.b_pidfd_live is True,
                     "original A exit or live B identity missing")
        self.exit_ns = now
        self.phase = "exited"

    def finish_coverage(self, now):
        """Called at local seal after independently evidenced B closeout and cleanup."""
        self.require(self.phase == "exited", "A exit missing at seal")
        self._covered(now)
        self.require(now >= self.exit_ns + 10 * SECOND, "post-exit window incomplete")
        self.phase = "sealed"
